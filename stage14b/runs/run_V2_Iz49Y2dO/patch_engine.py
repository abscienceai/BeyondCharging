
import ast
import sys
import hashlib
import json
import types
import random

from pathlib import Path


OLD_SCRIPT = Path(sys.argv[1])
NEW_SCRIPT = Path(sys.argv[2])
NETWORK = Path(sys.argv[3])

RUN = NEW_SCRIPT.parent


def require(ok, message):

    if not ok:
        raise RuntimeError(str(message))


def digest(path):

    return hashlib.sha256(
        path.read_bytes()
    ).hexdigest()


original_script_hash = digest(OLD_SCRIPT)

original_network_hash = digest(NETWORK)


ENGINE = r'''
def engines(source):

    import ast

    old = types.ModuleType('frozen_network')

    exec(
        compile(
            source,
            'frozen_network.py',
            'exec'
        ),
        old.__dict__
    )

    tree = ast.parse(source)


    # ========================================================
    # STRUCTURAL SOURCE VALIDATION
    # ========================================================

    def one(items, label):

        items = list(items)

        require(
            len(items) == 1,

            f'AST pattern {label}: '
            f'expected 1, found {len(items)}'
        )

        return items[0]


    def expr(s):

        return ast.parse(
            s,
            mode='eval'
        ).body


    sim = one(

        (
            n for n in tree.body

            if isinstance(n, ast.FunctionDef)

            and n.name == 'simulate'
        ),

        'simulate'
    )


    # ========================================================
    # 1. TRAVEL ENERGY REQUIREMENT
    # ========================================================

    check = one(

        (
            n for n in ast.walk(sim)

            if isinstance(n, ast.FunctionDef)

            and n.name == 'check'
        ),

        'check'
    )

    require(

        [a.arg for a in check.args.args]
        == ['i', 'o', 'q'],

        'Check function signature changed'
    )

    adjustment = ast.parse(

        'q = q + '
        'TRAVEL_AC_PER_MIN * travel[o][i]'

    ).body[0]

    check.body.insert(
        0,
        adjustment
    )


    # ========================================================
    # 2. SIMULTANEOUS ARRIVAL ORDERING
    # ========================================================

    loop = one(

        (
            n for n in ast.walk(sim)

            if isinstance(n, ast.For)

            and ast.unparse(n.target)
            == '(jid, o, z, q)'

            and isinstance(n.iter, ast.Call)

            and ast.unparse(n.iter.func)
            == 'arrivals.get'
        ),

        'arrival loop'
    )

    original_iteration = loop.iter

    loop.iter = ast.IfExp(

        test=expr(
            "policy == 'NETWORK_SMALL_FIRST'"
        ),

        body=ast.Call(

            func=ast.Name(
                id='sorted',
                ctx=ast.Load()
            ),

            args=[
                original_iteration
            ],

            keywords=[

                ast.keyword(

                    arg='key',

                    value=expr(
                        'lambda j: (j[3], j[0])'
                    )
                )
            ]
        ),

        orelse=original_iteration
    )


    # ========================================================
    # 3. ADVANCED FEASIBLE SITE RANKING
    # ========================================================

    rank = one(

        (
            n for n in loop.body

            if isinstance(n, ast.Assign)

            and any(

                ast.unparse(t) == '(i, x)'

                for t in n.targets
            )

            and isinstance(n.value, ast.Call)

            and ast.unparse(n.value.func) == 'min'

            and n.value.args

            and ast.unparse(n.value.args[0])
            == 'viable'
        ),

        'viable site ranking'
    )

    ranking_source = """
if policy == 'NETWORK_HEADROOM':

    i, x = min(

        viable,

        key=lambda v: (
            -v[1][4],
            v[1][0],
            v[0]
        )
    )

elif policy == 'NETWORK_POWER_MARGIN':

    i, x = min(

        viable,

        key=lambda v: (

            -(
                power[v[0]]
                - AUX
                - 60 * (

                    v[1][3]

                    + sum(

                        j['rate']

                        for j in active[v[0]]
                    )
                )
            ),

            -v[1][4],

            v[1][0],

            v[0]
        )
    )

else:

    pass
"""

    ranking = ast.parse(
        ranking_source
    ).body[0]

    # Keep the original ranking unchanged
    # for the original network policies.

    ranking.orelse[0].orelse = [
        rank
    ]

    loop.body[
        loop.body.index(rank)
    ] = ranking


    # ========================================================
    # 4. CONSISTENT ENERGY RESERVATION
    # ========================================================

    app = one(

        (
            n for n in ast.walk(loop)

            if isinstance(n, ast.Call)

            and ast.unparse(n.func)
            == 'active[i].append'
        ),

        'active reservation'
    )

    require(

        len(app.args) == 1,

        'Unexpected reservation argument count'
    )

    record = app.args[0]

    energy_expression = (

        'q + TRAVEL_AC_PER_MIN * delay'
    )

    if (

        isinstance(record, ast.Call)

        and ast.unparse(record.func) == 'dict'
    ):

        kw = one(

            (
                k for k in record.keywords

                if k.arg == 'q'
            ),

            'reserved energy keyword'
        )

        require(

            ast.unparse(kw.value) == 'q',

            'Reserved energy expression changed'
        )

        kw.value = expr(
            energy_expression
        )

    elif isinstance(record, ast.Dict):

        ix = one(

            (
                i

                for i, k in enumerate(record.keys)

                if isinstance(k, ast.Constant)

                and k.value == 'q'
            ),

            'reserved energy key'
        )

        require(

            ast.unparse(record.values[ix]) == 'q',

            'Reserved energy expression changed'
        )

        record.values[ix] = expr(
            energy_expression
        )

    else:

        raise RuntimeError(

            'Unsupported reservation record: '

            + ast.unparse(record)
        )


    # ========================================================
    # 5. BUILD ISOLATED EXTENDED SIMULATOR
    # ========================================================

    ast.fix_missing_locations(tree)

    s = ast.unparse(tree) + '\n'

    new = types.ModuleType(
        'extended_network'
    )

    new.TRAVEL_AC_PER_MIN = 0.

    exec(

        compile(

            s,

            'extended_network.py',

            'exec'
        ),

        new.__dict__
    )

    print(

        'STRUCTURAL ENGINE EXTENSIONS: 4/4 PASS',

        flush=True
    )

    return old, new, s

'''


# ============================================================
# REPLACE ONLY THE ENGINE CONSTRUCTION FUNCTION
# ============================================================

source = OLD_SCRIPT.read_text(
    encoding='utf-8'
)

tree = ast.parse(source)

functions = [

    n for n in tree.body

    if isinstance(n, ast.FunctionDef)

    and n.name == 'engines'
]

require(

    len(functions) == 1,

    'Original engine constructor not unique'
)

old_function = functions[0]

lines = source.splitlines(
    keepends=True
)

patched = (

    ''.join(
        lines[:old_function.lineno - 1]
    )

    + ENGINE.strip()

    + '\n\n'

    + ''.join(
        lines[old_function.end_lineno:]
    )
)

new_tree = ast.parse(patched)

# Verify that all other top-level code remains
# structurally identical.

def unchanged_nodes(tree):

    return [

        ast.dump(
            n,
            include_attributes=False
        )

        for n in tree.body

        if not (

            isinstance(n, ast.FunctionDef)

            and n.name == 'engines'
        )
    ]


require(

    unchanged_nodes(tree)
    == unchanged_nodes(new_tree),

    'Unexpected modification outside engines()'
)

NEW_SCRIPT.write_text(

    patched,

    encoding='utf-8'
)

print(
    'PATCHED SCRIPT SYNTAX: PASS',
    flush=True
)

print(
    'NON-ENGINE SOURCE EQUIVALENCE: PASS',
    flush=True
)


# ============================================================
# ACTUAL FROZEN ENGINE PREFLIGHT
# ============================================================

namespace = {

    'types': types,

    'require': require
}

exec(
    ENGINE,
    namespace
)

engine_builder = namespace['engines']

network_text = NETWORK.read_text(
    encoding='utf-8'
)

try:

    old, new, generated = engine_builder(
        network_text
    )

except Exception:

    print(
        '\nACTUAL SIMULATOR STRUCTURE:'
    )

    for n in ast.parse(network_text).body:

        if (

            isinstance(n, ast.FunctionDef)

            and n.name == 'simulate'
        ):

            print(
                ast.get_source_segment(
                    network_text,
                    n
                )
            )

    raise


(RUN / 'extended_network.py').write_text(

    generated,

    encoding='utf-8'
)


# ============================================================
# TARGETED ANALYTICAL TESTS
# ============================================================

ref = {

    10: 11.459246260634478,

    15: 17.153,

    20: 23.587159586323544,

    25: 28.317757793915916
}

old.tests(ref)

new.tests(ref)

print(
    'ORIGINAL AND EXTENDED BOUNDARY TESTS: PASS',
    flush=True
)


# ============================================================
# SYNTHETIC MATCHED REGRESSION
# ============================================================

rng = random.Random(20261214)

regression_count = 0

new_policy_count = 0

travel_count = 0

old_policies = (

    'LOCAL_ADMIT',

    'NEAREST_ADMIT',

    'NETWORK_ADMIT'
)

new_policies = (

    'NETWORK_HEADROOM',

    'NETWORK_POWER_MARGIN',

    'NETWORK_SMALL_FIRST'
)


for fault in (

    'NOMINAL',

    'PHASED_DERATE',

    'ACCESS_LOSS'
):

    for pattern in (

        'BALANCED',

        'HOTSPOT'
    ):

        for deadline in (20, 30):

            loads = [

                [

                    (
                        rng.random() * 70,

                        rng.random() * 60
                    )

                    for _ in range(180)
                ]

                for i in range(4)
            ]

            initial = [

                rng.uniform(50, 100)

                for i in range(4)
            ]

            jobs = old.make_jobs(

                ref,

                3,

                pattern
            )

            power = (

                lambda i, t:

                    old.actual_power(
                        fault,
                        i,
                        t
                    )
            )

            access = [

                fault != 'ACCESS_LOSS',

                True,

                True,

                True
            ]

            new.TRAVEL_AC_PER_MIN = 0.


            # --------------------------------------------
            # Original policies must remain unchanged.
            # --------------------------------------------

            for policy in old_policies:

                a = old.simulate(

                    loads,

                    initial,

                    jobs,

                    policy,

                    power,

                    access,

                    old.TRAVEL,

                    2,

                    deadline,

                    ref[20]
                )

                b = new.simulate(

                    loads,

                    initial,

                    jobs,

                    policy,

                    power,

                    access,

                    old.TRAVEL,

                    2,

                    deadline,

                    ref[20]
                )

                require(

                    a == b,

                    (

                        'Synthetic regression mismatch',

                        fault,

                        pattern,

                        deadline,

                        policy
                    )
                )

                regression_count += 1


            # --------------------------------------------
            # Advanced assignment policies.
            # --------------------------------------------

            for policy in new_policies:

                x = new.simulate(

                    loads,

                    initial,

                    jobs,

                    policy,

                    power,

                    access,

                    old.TRAVEL,

                    2,

                    deadline,

                    ref[20]
                )

                require(

                    0 <= x['completed']
                    <= x['admitted']
                    <= len(jobs),

                    'Invalid completion accounting'
                )

                require(

                    x['max_site_balance_error_kwh']
                    < 1e-6,

                    'Energy balance violation'
                )

                new_policy_count += 1


            # --------------------------------------------
            # Additional travel-energy sensitivity.
            # --------------------------------------------

            new.TRAVEL_AC_PER_MIN = .30 / .88

            x = new.simulate(

                loads,

                initial,

                jobs,

                'NETWORK_ADMIT',

                power,

                access,

                old.TRAVEL,

                2,

                deadline,

                ref[20]
            )

            require(

                x['max_site_balance_error_kwh']
                < 1e-6,

                'Travel-energy balance violation'
            )

            new.TRAVEL_AC_PER_MIN = 0.

            travel_count += 1


require(
    regression_count == 36,
    'Unexpected regression count'
)

require(
    new_policy_count == 36,
    'Unexpected policy test count'
)

require(
    travel_count == 12,
    'Unexpected travel test count'
)

require(

    digest(OLD_SCRIPT)
    == original_script_hash,

    'Previous experiment script was modified'
)

require(

    digest(NETWORK)
    == original_network_hash,

    'Frozen network source was modified'
)


# ============================================================
# PREFLIGHT REPORT
# ============================================================

summary = {

    'status': 'STRUCTURAL_ENGINE_PREFLIGHT_PASS',

    'structural_extensions': 4,

    'original_policy_regressions': regression_count,

    'advanced_policy_tests': new_policy_count,

    'travel_energy_tests': travel_count,

    'non_engine_source_equivalence': 'PASS',

    'original_network_unchanged': True,

    'previous_script_unchanged': True,

    'original_network_sha256': original_network_hash,

    'previous_script_sha256': original_script_hash,

    'patched_script_sha256': digest(NEW_SCRIPT),

    'extended_network_sha256': digest(

        RUN / 'extended_network.py'
    )
}

(RUN / 'preflight_summary.json').write_text(

    json.dumps(
        summary,
        indent=2
    ) + '\n',

    encoding='utf-8'
)

print()
print("=" * 70)
print("STAGE 14B V2 PREFLIGHT")
print("=" * 70)

print(
    "ORIGINAL POLICY REGRESSIONS:",
    regression_count,
    "PASS"
)

print(
    "ADVANCED POLICY TESTS:",
    new_policy_count,
    "PASS"
)

print(
    "TRAVEL ENERGY TESTS:",
    travel_count,
    "PASS"
)

print(
    "ORIGINAL NETWORK UNCHANGED: PASS"
)

print(
    "PREVIOUS SCRIPT UNCHANGED: PASS"
)

print(
    "PREFLIGHT STATUS: PASS"
)

print("=" * 70)

