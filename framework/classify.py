"""Rank optimization families from public task semantics, without executing a checker."""

import ast
import re
from collections import deque


SET_COVERING = r"set covering|cover(?:s|ed|ing)? (?:each|every|all) (?:[a-z]+ ){1,3}at least once"

# Each signal has a strength and one or more required terms. A signal counts once
# per source, regardless of the number of matching words, keys, or instances.
FAMILIES = {
    "routing": (
        ("named routing model", 3, r"vehicle routing|travel(?:l)?ing salesm[ae]n|orienteering|dial a ride|arc routing"),
        ("routes and transport", 3, r"routes?|tours?", r"depots?|vehicles?|fleets?|travel(?:ling)?"),
        ("depot and travel", 2, r"depots?", r"travel (?:times?|distances?)|distance matrix|route (?:length|duration)"),
        ("visit sequence", 2, r"visits?|visited|serve[sd]?", r"stops?|customers?|cities|depots?", r"travel|tours?|routes?"),
    ),
    "scheduling": (
        ("named scheduling model", 3, r"job shop|flow shop|open shop|parallel machines?|project schedul\w+|unit commitment|timetabling|crew rostering"),
        ("jobs on resources", 3, r"jobs?|operations?|tasks?|shifts?", r"machines?|processors?|workers?|resources?",
         r"durations?|processing times?|start times?|makespan|schedule[sd]?"),
        ("schedule timing", 2, r"makespan|sequence dependent setup|shift scheduling|machine schedule|machine of"),
        ("ordered tasks", 2, r"precedence|non overlap|nonoverlap|finish before|overlapping shifts", r"jobs?|operations?|tasks?|shifts?"),
        ("order scheduling", 3, r"jobs?|orders?|tasks?|workloads?", r"release dates?|due dates?|completion periods?|tardiness",
         r"schedul\w*|overtime|workforce|processing times?|work content|start and finish"),
        ("workforce resource scheduling", 3, r"workforce|staff(?:ing)?|employees?|technicians?|nurses?|drivers?|workers?",
         r"shifts?|work periods?|work hours|working hours|availability|time slots?|duty periods?|work patterns?|rosters?"),
        ("pre-enumerated duties", 2, r"(?:driver|crew|staff) duties|duty (?:pool|patterns?|proposals?|columns?)", r"select\w*|choos\w*|available|enumerat\w*|supplied|candidates?|cover\w*"),
    ),
    "network_flow": (
        ("named flow model", 3, r"(?:multi ?)?commodity flow|network flow|min(?:imum)? cost flow|max(?:imum)? flow|flow conservation|transshipment"),
        ("commodities on arcs", 3, r"commodit(?:y|ies)|shipments?|flow", r"arcs?|links?", r"capacit(?:y|ies)|paths?|balances?"),
        ("origin and destination flow", 2, r"origins?|sources?", r"destinations?|sinks?", r"commodit(?:y|ies)|flows?|arc capacit(?:y|ies)"),
    ),
    "facility_location": (
        ("named location model", 3, r"facility location|warehouse location|plant location|hub location|p median|p center"),
        ("open facilities", 3, r"open(?:ed|ing)? facilit(?:y|ies)|open(?:ed|ing)? warehouses?|opening costs?|installed capacity"),
        ("facilities serving demand", 2, r"facilit(?:y|ies)|warehouses?|plants?", r"customers?|demand|shipments?|shipping costs?", r"open|closed|fixed costs?|locations?|assignments?"),
        ("site selection", 3, r"(?:selected|chosen|installed|built|opened|open) (?:stations?|sites?|facilities|hubs?|warehouses?|plants?)|selected to host"),
        ("hub or station siting", 3, r"hubs?|(?:service|charging|refuel(?:ing|ling)?|fuel|recharge) stations?",
         r"candidate sites?|hub locations?|sit(?:e|es|ing)|install\w*|establish\w*|locate|locating|open\w*|build\w*|placement|decide where"),
    ),
    "exact_cover": (
        ("named cover model", 3, r"exact cover|set partitioning"),
        ("elements covered exactly once", 3, r"cover(?:s|ed|ing)? (?:[a-z]+ ){0,5}exactly once|covered by exactly one"),
    ),
    "assignment": (
        ("named assignment model", 3, r"(?:linear|quadratic|generalized) assignment|bipartite matching|one to one (?:assignment|matching)"),
        ("paired decisions", 2, r"assign(?:s|ed|ment)?|match(?:es|ed|ing)?", r"agents?|workers?|students?|jobs?|tasks?|positions?|pairs?", r"one|exactly|per (?:row|column|worker|job)"),
        ("assignment output", 2, r"assignment|matching", r"columns?|assigned to|cost matrix|costs"),
    ),
    "packing": (
        ("named packing model", 3, r"bin packing|strip packing|rectangle packing|set packing|cutting stock|container loading|pallet loading"),
        ("items in containers", 3, r"items?|pieces?|rectangles?|boxes?|products?", r"bins?|containers?|pallets?|strips?", r"sizes?|dimensions?|capacit(?:y|ies)|pack(?:ed|ing)?|widths?"),
        ("nonoverlapping pieces", 2, r"non overlap|nonoverlap|overlap|placements?", r"rectangles?|boxes?|pieces?", r"widths?|heights?|dimensions?"),
    ),
    "knapsack": (
        ("named knapsack model", 3, r"knapsack"),
        ("value under weight limit", 3, r"weights?|sizes?", r"values?|profits?|rewards?", r"capacit(?:y|ies)|weight limits?|weight budgets?"),
        ("chosen items", 2, r"choos(?:e|ing)|select(?:ed|ion)?", r"items?", r"weights?|profits?|values?"),
    ),
    "graph": (
        ("named graph model", 3, r"cliques?|vertex cover|independent set|graph colou?ring|steiner tree|spanning tree|max(?:imum)? cut|shortest path|dominating set"),
        ("graph topology", 2, r"graphs?|vert(?:ex|ices)", r"edges?|adjacency|neighbors?", r"colors?|colours?|connected|components?|paths?|conflicts?|degrees?"),
    ),
    "inventory": (
        ("named inventory model", 3, r"inventory (?:control|planning|balance)|lot siz(?:e|ing)|economic order quantity|inventory routing|order up to|base stock|reorder point"),
        ("stock across periods", 3, r"inventor(?:y|ies)|stocks?", r"periods?|days?|weeks?|months?", r"replenish\w*|demand|production|orders?"),
        ("holding and shortages", 2, r"holding costs?|backlogs?|back orders?|backorders?|safety stocks?", r"inventor(?:y|ies)|stocks?|demand"),
        ("retail stock decisions", 2, r"retail(?:ers?| stores?)|stores?|products?", r"stocks?|inventor(?:y|ies)|replenish\w*",
         r"orders?|demand|prices?|sales|stockouts?"),
    ),
    "linear": (
        ("linear model", 3, r"linear program(?:ming)?|linear optimization|linear objective|continuous variables"),
        ("matrix model", 2, r"constraint matrix|coefficient matrix|objective coefficients", r"constraints?|bounds?|cost vector|right hand side"),
    ),
    "integer": (
        ("integer model", 3, r"mixed integer|integer program(?:ming)?|integer optimization|milp|mip|ilp|binary variables?|integer variables?"),
        ("discrete decision variables", 2, r"binary|integers?|integrality", r"variable(?:s| values)|decision variables?|variable types?"),
        ("set covering model", 3, SET_COVERING),
    ),
}

FEATURES = {
    "time_windows": (r"time windows?|windows? at (?:all )?stops",),
    "pickup_delivery": (r"pick\s?ups?|collect (?:goods|parcels|passengers|loads)", r"deliver(?:y|ies)|drop(?:s| offs?)?"),
    "heterogeneous_fleet": (r"heterogeneous (?:vehicle )?fleet|(?:multiple|different) vehicle types?|different vehicle capacit(?:y|ies)|vehicle (?:specific|dependent) (?:costs?|capacit(?:y|ies))",),
    "required_edges": (r"required (?:edges?|arcs?|links?)|(?:capacitated )?arc routing|serve (?:each|all) (?:edges?|arcs?)|edge demands?",),
    "robust": (r"robust optimization|robust (?:model|solution|feasibility|constraints?)|worst case|uncertainty sets?",),
    "stochastic": (r"stochastic|scenario probabilit(?:y|ies)|probability weighted",),
    "scenarios": (r"scenarios?",),
    "set_covering": (SET_COVERING,),
    "precedence": (r"precedence|predecessors?|successor constraints?|finish before|end before",),
    "integer": (r"mixed integer|integer variables?|binary (?:decisions?|numbers?|variables?)|integer program(?:ming)?|integrality|milp|mip|ilp",),
    "divisible": (r"divisible|continuous (?:variables?|shipments?|flows?)|split deliver(?:y|ies)|splittable (?:flows?|demands?)|fractional (?:flows?|shipments?|quantities)",),
    "prizes": (r"prizes?|prize collecting|orienteering",),
    "ride_time": (r"ride times?|ride durations?|maximum ride",),
    "unsplittable_flow": (r"unsplit|unsplittable|single path per commodity|one path per commodity",),
    "multiple_depots": (r"multiple depots?|multi depot|different depots?|depot assignments?",),
    "single_depot": (r"single depot|one depot|common depot|same depot",),
    "homogeneous_fleet": (r"homogeneous (?:vehicle )?fleet|identical vehicles?|uniform vehicle capacit(?:y|ies)",),
    "fixed_fleet": (r"fixed fleet|fixed number of vehicles|limited fleet|at most [a-z0-9]+ vehicles",),
    "unlimited_fleet": (r"unlimited (?:number of )?(?:vehicles|trucks|(?:(?:depot to depot|round trip) )?routes)|unlimited (?:vehicle )?fleet|unbounded fleet|no (?:upper )?limit on (?:the number of )?(?:vehicles|trucks|routes)",),
    "symmetric_costs": (r"symmetric (?:costs?|distances?|distance matrix|travel (?:times?|costs?))",),
    "capacitated_vehicle_routing": (r"cvrp|capacitated vehicle routing",),
    "open_routes": (r"open routes?|open vehicle routing|need not return|do not return to (?:the )?depot",),
    "service_times": (r"service times?|service durations?",),
    "route_duration": (r"route durations?|route time limits?|maximum route times?",),
    "multidimensional": (r"multi dimensional|multidimensional|multiple (?:dimensions?|capacity constraints?)",),
    "optional_jobs": (r"optional (?:jobs?|tasks?|operations?)|rejected (?:jobs?|tasks?)|select a subset of jobs",),
    "nonidentical_machines": (r"unrelated (?:parallel )?machines?|non identical machines?|nonidentical machines?|machine dependent (?:durations?|processing times?)",),
    "setup_times": (r"setup times?|changeover times?|sequence dependent setups?",),
    "release_dates": (r"release dates?|release times?|ready times?",),
    "machine_eligibility": (r"machine eligibility|eligible machines?|allowed machines?",),
    "load_balance": (r"load balanc(?:e|ing)|(?:load|workload) deviations?|balanced workloads?",),
    "weighted_tardiness": (r"weighted tardiness|tardiness penalties|tardiness weights",),
    "job_shop": (r"job shop",),
    "duty_partition": (r"duty partition|set partitioning over (?:a )?(?:given |supplied )?(?:crew )?duties",),
}

SOURCE_WEIGHTS = {"statement": 4, "input_schema": 3, "output_schema": 3, "instances": 2, "checker": 1}
GENERIC = {"integer", "linear"}
METADATA = {
    "source", "sources", "provenance", "citation", "citations", "references", "reference",
    "reference value", "reference values", "reference objective", "reference solution", "reference score",
    "baseline", "baseline value", "objective value", "file", "files", "filename", "ref",
    "file name", "slug", "paper id", "problem class", "category", "metadata", "title", "id", "schema",
    "comment", "examples", "example", "default", "const", "paper", "author", "authors",
}
WORD = re.compile(r"[a-z0-9]+")
CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")
FIELD = re.compile(r"[a-zA-Z][a-zA-Z0-9_ -]{0,79}")
NEGATION = re.compile(r"\b(?:no|without|ignore[sd]?) (?:any |the )?(?:[a-z]+ ){0,2}$")


def normalize(text):
    return " ".join(WORD.findall(CAMEL.sub(" ", text).lower()))


def fragments(value, strings):
    """Read a bounded sample of keys and, for schemas, descriptions or text."""
    pending = deque([(value, 0)])
    result = set()
    visited = 0
    while pending and visited < 500:
        item, depth = pending.popleft()
        visited += 1
        if isinstance(item, str) and strings:
            result.update(normalize(line) for line in re.split(r"[.;\n]+", item[:60_000]))
        elif isinstance(item, dict) and depth < 6:
            for key in sorted(item)[:100]:
                label = normalize(key[:100])
                if label in METADATA or item[key] is False:
                    continue
                result.add(label)
                pending.append((item[key], depth + 1))
        elif isinstance(item, list) and depth < 6:
            pending.extend((entry, depth + 1) for entry in item[:4])
    return result - {""}


def checker_terms(source):
    """Keep identifiers and field accesses, excluding comments and other strings."""
    try:
        tree = ast.parse(source or "") if len(source or "") <= 300_000 else None
    except (SyntaxError, ValueError, RecursionError):
        tree = None
    if tree is None:
        return set()
    terms = set()
    for node in ast.walk(tree):
        field = None
        if isinstance(node, ast.Name):
            terms.add(normalize(node.id))
        elif isinstance(node, ast.Attribute):
            terms.add(normalize(node.attr))
        elif isinstance(node, ast.Subscript):
            field = node.slice
        elif (isinstance(node, ast.Call) and node.args and isinstance(node.func, ast.Attribute)
              and node.func.attr in {"get", "pop", "setdefault"}):
            field = node.args[0]
        if isinstance(field, ast.Constant) and isinstance(field.value, str) and FIELD.fullmatch(field.value):
            terms.add(normalize(field.value))
    return terms - METADATA - {""}


def patterns(terms):
    return tuple(re.compile(r"\b(?:" + term + r")\b") for term in terms)


FAMILY_RULES = {
    family: [(signal, strength, patterns(terms)) for signal, strength, *terms in rules]
    for family, rules in FAMILIES.items()
}

# Time windows and stochastic data can each be expressed directly or by paired fields.
FEATURE_RULES = {name: (patterns(terms),) for name, terms in FEATURES.items()}
FEATURE_RULES["time_windows"] += (patterns((r"earliest (?:time|start|arrival)", r"latest (?:time|start|arrival)")),)
FEATURE_RULES["stochastic"] += (patterns((r"scenarios?", r"probabilit(?:y|ies)|expected (?:cost|profit|objective)")),)
PICKUP, DELIVERY = FEATURES["pickup_delivery"]
SEPARATE = r"(?:different|separate) (?:vehicles|trucks|routes)"
PAIR = rf"(?:{PICKUP}) (?:[a-z]+ ){{0,8}}(?:{DELIVERY})|(?:{DELIVERY}) (?:[a-z]+ ){{0,8}}(?:{PICKUP})"
FEATURE_RULES["separate_pickup_delivery"] = (
    patterns((r"(?:separate|independent) pickup(?: and)? deliver(?:y|ies)",)),
    patterns((rf"(?:{PAIR}) (?:[a-z]+ ){{0,18}}{SEPARATE}",)),
)
SAME_VEHICLE = patterns((rf"(?:{PAIR}) (?:[a-z]+ ){{0,8}}(?:must|required to) (?:[a-z]+ ){{0,6}}(?:same|single) (?:vehicle|truck|route)",))[0]


def present(pattern, content):
    for match in pattern.finditer(content):
        prefix = content[max(0, match.start() - 40):match.start()]
        if not NEGATION.search(prefix):
            return True
    return False


def classify(task: dict, instances: list[dict], checker: str) -> dict:
    """Return a ranked, JSON-ready explanation, using only the public evidence."""
    instance_keys = set()
    for instance in instances:
        instance_keys.update(fragments(instance, strings=False))
    sources = {
        field: fragments(task.get(field), strings=True)
        for field in ("statement", "input_schema", "output_schema")
    }
    sources.update(instances=instance_keys, checker=checker_terms(checker))
    content = {source: " | ".join(sorted(terms)) for source, terms in sources.items()}

    evidence = []
    scores = {}
    for family, rules in FAMILY_RULES.items():
        score = 0
        for source, sample in content.items():
            for signal, strength, terms in rules:
                if all(present(term, sample) for term in terms):
                    weight = strength * SOURCE_WEIGHTS[source]
                    evidence.append({"family": family, "source": source, "signal": signal, "weight": weight})
                    score += weight
        if score:
            scores[family] = score

    # The checker's incidental names (such as expected_value or vehicle_type)
    # do not establish constraints on their own.
    feature_text = " | ".join(sample for source, sample in content.items() if source != "checker")
    features = sorted(name for name, rules in FEATURE_RULES.items()
                      if any(all(present(term, feature_text) for term in terms) for terms in rules))
    if "separate_pickup_delivery" in features and present(SAME_VEHICLE, feature_text):
        features.remove("separate_pickup_delivery")
    # Commodity flows and shortest paths can be inputs to a location model.
    # Prefer an explicit site-selection witness when no decisions on arcs
    # are requested. Preserve the conflicting evidence and lower confidence.
    site_witness = any(e["source"] == "output_schema" and e["signal"] == "site selection"
                       for e in evidence)
    arc_witness = re.search(r"\b(?:arc flows?|flows? on|edge flows?|flow by|selected paths?|paths? used)\b",
                            content["output_schema"])
    ranked = sorted(scores, key=lambda family: (-scores[family], family))
    # Matrix and integer clues are common in structured models. They are useful
    # for a fallback, while the domain's own structure guides the primary choice.
    structured = [family for family in ranked if family not in GENERIC and scores[family] >= 8]
    contenders = structured or [family for family in ranked if scores[family] >= 8]
    if not structured and "integer" in contenders and "linear" in contenders and "integer" in features:
        contenders.remove("integer")
        contenders.insert(0, "integer")
    if (site_witness and not arc_witness and "facility_location" in contenders
            and contenders[0] in ("network_flow", "graph")):
        contenders.remove("facility_location")
        contenders.insert(0, "facility_location")
    family = contenders[0] if contenders else "unknown"
    confidence = "low"
    if contenders:
        score = scores[family]
        runner_up = next((scores[other] for other in contenders[1:]
                          if family not in GENERIC or other not in GENERIC), 0)
        support = {row["source"] for row in evidence if row["family"] == family}
        if score - runner_up >= 5 and score >= 1.25 * runner_up:
            confidence = "high" if len(support) >= 2 and score >= 17 else "medium"
    return {
        "family": family,
        "features": features,
        "confidence": confidence,
        "alternatives": [{"family": other, "score": scores[other]} for other in ranked if other != family],
        "evidence": evidence,
        "scores": scores,
    }
