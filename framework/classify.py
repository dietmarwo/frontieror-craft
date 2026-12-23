"""Rank optimization families from public task semantics, without executing a checker."""

import ast
import json
import re
from collections import deque

from scheduling_features import ORDERED_STATIONS, SCHEDULING_FEATURES
from scheduling_strategies import STRATEGIES as SCHEDULING_STRATEGIES

SET_COVERING = r"set covering|cover(?:s|ed|ing)? (?:each|every|all) (?:[a-z]+ ){1,3}at least once"
# Pure graph colouring: a named model or the adjacency rule, together with a
# colour-count objective. Variants with another objective or extra rules are
# recognized separately so that they do not reach the colouring mode.
COLOURING_MODEL = (r"(?:graph|vertex|node) colou?ring(?: problem)?|chromatic number|proper (?:vertex |node )?colou?rings?"
                   r"|minimum colou?ring|colou?ring (?:problem|of (?:the |a |an )?(?:undirected |given |input )?graph(?! edges?\b))")
COLOURED_PAIR = (r"(?:adjacent|neighbou?ring) (?:vertices|nodes)|(?:vertices|nodes) (?:joined|connected|linked) by an edge"
                 r"|(?:both |two )?(?:endpoints|ends) of (?:each|every|any|an) edge")
COLOURING_RULE = (rf"(?:{COLOURED_PAIR}) (?:(?!not |need )[a-z]+ ){{0,4}}(?:different|distinct) colou?rs?"
                  rf"|(?:{COLOURED_PAIR}) (?:(?!not )[a-z]+ ){{0,2}}colou?red differently"
                  rf"|no two (?:{COLOURED_PAIR}) (?:[a-z]+ ){{0,3}}(?:the same|a|one) colou?r"
                  rf"|(?:{COLOURED_PAIR}) (?:[a-z]+ ){{0,2}}(?:not|cannot|never) (?:[a-z]+ ){{0,3}}(?:the same|a|one) colou?r")
# Family evidence beyond the named "graph colouring", which the named graph model already counts.
COLOURING_FAMILY = (r"(?:vertex|node) colou?ring|chromatic number|proper (?:vertex |node )?colou?rings?|minimum colou?ring|"
                    + COLOURING_RULE)
COLOUR_COUNT = (r"(?:minimi[sz]e|minimi[sz]ing|fewest|smallest|minimum|least|as few) (?:possible )?(?:the |total )?"
                r"(?:number of )?(?:distinct |different )?colou?rs?|number of (?:distinct |different )?colou?rs?(?: used)?|colou?rs? used"
                r"|num colou?rs|colou?r count|(?:determine|compute|find|minimi[sz]e) (?:the )?chromatic number"
                r"|minimum (?:vertex |graph |node )?colou?ring|optimal (?:proper )?(?:vertex |graph |node )?colou?ring")

# A decision about which things to take. Many tasks call them projects, orders or pieces.
THINGS = (r"(?:items?|objects?|projects?|investments?|proposals?|products?|goods|parcels?|pieces?|elements?|options?"
          r"|orders?|bids?|assets?|blocks?|entr(?:y|ies))")
WEIGHT_AND_VALUE = (r"(?:(?:weights?|sizes?) (?:[a-z]+ ){0,3}(?:values?|profits?|rewards?)"
                    r"|(?:values?|profits?|rewards?) (?:[a-z]+ ){0,3}(?:weights?|sizes?))")


def selection(things):
    """Match wording that takes or leaves some of the things."""
    taken = r"(?:chosen|selected|picked|packed|taken|included|accepted|loaded|funded)"
    return (r"(?:choos(?:e|es|ing)|select(?:s|ed|ing|ion of)?|pick(?:s|ed|ing)?|pack(?:s|ed|ing)?|take|taking"
            r"|includ(?:e|ing)|accept(?:s|ed|ing)?|load(?:s|ed|ing)?|fund(?:s|ed|ing)?|extract(?:s|ed|ing)?|chosen"
            r"|(?<!\bin )which)"
            r" (?:(?:the|a|an|some|which|any|each|every|all|exactly|at|most|least|one|k|n|subset|set|of|or|rejects?"
            rf"|available|candidate|compatible|cargo) ){{0,5}}{things}"
            rf"|{things} (?:to (?:choose|select|pick|pack|take|include|accept|load|fund)|(?:is|are|be) {taken}|{taken}"
            rf")|(?!order you ){things} you (?:choose|select|pick|pack|take)|assign {things} to"
            rf"|(?:each|every) {things} whether")


ITEM_VALUE = r"(?<!objective )(?<!expected )(?<!reference )(?<!baseline )values?|profits?|rewards?"
# Lot sizing decides quantities and belongs to inventory. A bare "starts" is no timing decision.
TIMED_LOTS = (r"batch(?:es)?|(?<!\ba )(?<!parking )lots?(?! of| siz\w*)",
              r"furnaces?|ovens?|batch (?:processing )?machines?|reactors?|workcenters?|work centers?",
              r"start times?|(?:must|can|may|cannot) start|durations?|processing times?|schedul\w*")

STAGED_JOBS = (r"jobs?|tasks?", r"stages?", r"checkpoints?|preemptions?", r"start (?:slots?|times?)",
               r"capacity|resources?", r"deadlines?|release")
VEHICLE_DUTIES = (r"trips?", r"deadheads?|deadheading", r"charg(?:ing|ers?)", r"buses|vehicles?|trains?",
                  r"departure times?|slots?|timetable")
CYCLE_CHAINS = (r"(?:vertex|node) disjoint cycles?", r"chains?", r"directed arcs?|directed edges?|arcs?")
# Tests must be chosen. A scenario tree which only reveals demand belongs to its own domain.
OBSERVATION_POLICY = (r"policy|decision tree", r"scenarios?|faults?|diseases?|hypothes[ei]s", r"(?<!statistical )tests?|inspections?|diagnos\w*|probes?|measurements?",
                      r"same (?:observation |observed )?histor(?:y|ies)|indistinguishable scenarios"
                      r"|depend(?:s|ing)? on (?:[a-z]+ ){0,3}(?:results?|outcomes?|findings)",
                      r"next (?:decision|action|test)|(?:test|action) to (?:perform|take|run|do|apply) next|must (?:agree|coincide)")

# These family signals do not imply the stronger contracts of the corresponding
# scheduling specialists.
SERIAL_STATIONS = r"assembly line|" + ORDERED_STATIONS
OPERATING_ROOMS = r"operating (?:rooms?|theatres?|theaters?)|surgical (?:rooms?|suites?)"

RESOURCE_PROVISIONING = (
    r"renewable resources?",
    r"precedence|predecessors?",
    r"start times?",
    r"resource (?:provision(?:ing)?|investment) costs?|per unit costs? of provision",
    r"provision levels?|amounts? (?:of (?:each |a |the )?resources? )?provid(?:ed|ing)|capacities to (?:install|purchase|provide)",
)
NAMED_PROVISIONING = (r"resource (?:investment|availability cost) problems?",
                      r"precedence|predecessors?|successors?|projects?")
SUBMODULAR_SELECTION = (
    r"submodular (?:(?:set|set value|value|reward|utility) )?(?:functions?|objective|utility)|submodular (?:function )?maximi[sz]ation",
    r"(?:select|choos|pick|find)\w* (?:a |the )?subset|(?:over|among) (?:all )?subsets|ground set",
    r"cardinality (?:bound|limit|constraint)|(?:at most|up to|no more than|exactly) (?:[0-9]+|k) [a-z]+",
)
MARITIME_INVENTORY_ROUTING = (
    r"vessels?|ships?|tankers?",
    r"port (?:inventor(?:y|ies)|stocks?)"
    r"|(?:inventor(?:y|ies)|stocks?)(?: levels?)? (?:at|of|in) (?:each |every |any |the |all )?(?:ports?|terminals?)",
    # The route itself must be the decision. Words such as "load on each vessel route" name another one.
    r"(?:(?:determin|decid|choos)(?:es?|ing)|select(?:s|ing)?|plan(?:s|ning)?) (?:(?:the|a|an|its|their|optimal|best|cheapest|feasible|complete|for (?:each|every|all) (?:vessels?|ships?|tankers?)) )*"
    r"(?:(?:sequence|order) of ports|(?:vessel|ship|voyage|sailing) routes?|routes? of (?:the |each |every |all )?(?:vessels?|ships?|tankers?)"
    r"|(?:voyage|sailing) plans?|voyages|which ports (?:the |each |every )?(?:vessels?|ships?|tankers?) (?:visits?|calls?))",
    r"load(?:ed|ing|s)? (?:or|and) (?:discharg|unload)(?:ed|es|e|ing|s)?|cargo transfers?",
)
NAMED_MARITIME = (r"maritime inventory routing|inventory ship routing|ship inventory routing", r"ports?|terminals?")

# Each signal has a strength and one or more required terms. A signal counts once
# per source, regardless of the number of matching words, keys, or instances.
FAMILIES = {
    "routing": (
        ("named routing model", 3, r"vehicle routing|inventory routing|production routing|travel(?:l)?ing salesm[ae]n|orienteering|dial a ride|arc routing"),
        ("voyages with port inventory and cargo transfers", 3, *MARITIME_INVENTORY_ROUTING),
        ("routes and transport", 3, r"routes?|tours?", r"depots?|vehicles?|fleets?|travel(?:ling)?"),
        ("depot and travel", 2, r"depots?", r"travel (?:times?|distances?)|distance matrix|route (?:length|duration)"),
        ("visit sequence", 2, r"visits?|visited|serve[sd]?", r"stops?|customers?|cities|depots?", r"travel|tours?|routes?"),
        ("freight movements on roads", 3, r"trucks?|vehicles?", r"shipments?|cargo|freight",
         r"roads?|road segments?", r"departure times?|truck (?:depart\w*|movements?)"),
    ),
    "scheduling": (
        ("named scheduling model", 3, r"job shop|flow shop|open shop|parallel machines?|project schedul\w+|rcpsp|shift roster\w*|nurse (?:rostering|scheduling|roster)|unit commitment|timetabling|crew rostering"),
        ("priced renewable resource provisioning", 5, *RESOURCE_PROVISIONING),
        ("named resource investment model", 5, *NAMED_PROVISIONING),
        ("jobs on resources", 3, r"jobs?|operations?|tasks?|shifts?", r"machines?|processors?|workers?|resources?",
         r"durations?|processing times?|start times?|makespan|schedule[sd]?"),
        ("schedule timing", 2, r"makespan|sequence dependent setup|shift scheduling|machine schedule|machine of"),
        ("ordered tasks", 2, r"precedence|non overlap|nonoverlap|finish before|overlapping shifts", r"jobs?|operations?|tasks?|shifts?"),
        ("named line balancing model", 3, r"assembly line balanc(?:e|ing)"),
        ("serial station workloads", 5, SERIAL_STATIONS, r"tasks?|operations?|work elements?",
         r"cycle times?|takt time", r"precedence|predecessors?"),
        ("surgical scheduling recourse", 6, OPERATING_ROOMS, r"surgeries|surgery|surgical cases?|patients?|procedures?",
         r"scenarios?|stochastic|uncertain (?:surgery |surgical |case |procedure )?durations?",
         r"recourse|cancel\w*|postpone\w*"),
        ("order scheduling", 3, r"jobs?|orders?|tasks?|workloads?", r"release dates?|due dates?|completion periods?|tardiness",
         r"schedul\w*|overtime|workforce|processing times?|work content|start and finish"),
        ("workforce resource scheduling", 3, r"workforce|staff(?:ing)?|employees?|technicians?|nurses?|drivers?|workers?",
         r"shifts?|work periods?|work hours|working hours|availability|time slots?|duty periods?|work patterns?|rosters?"),
        ("pre-enumerated duties", 2, r"(?:driver|crew|staff) duties|duty (?:pool|patterns?|proposals?|columns?)", r"select\w*|choos\w*|available|enumerat\w*|supplied|candidates?|cover\w*"),
        ("checkpointed jobs", 3, *STAGED_JOBS),
        ("vehicle duties with charging", 3, *VEHICLE_DUTIES),
        ("timed batch processing", 3, *TIMED_LOTS),
        ("room and case timing", 3, r"cases?|operations?|procedures?", r"rooms?|wards?",
         r"planned starts?|start times?|room overtime|operating durations?", r"schedul\w*|assign\w*"),
        ("resource activity sequencing", 3, r"activities|operations?|tasks?",
         r"sorted by (?:their )?start times?|sort (?:[a-z]+ ){0,5}activit(?:y|ies) by start times?|no overlaps?|must not overlap",
         r"spacecraft|satellites?|equipment|machines?|processors?|workers?|resources?",
         r"start(?:s| time| times)?|durations?"),
    ),
    "network_design": (
        ("named network design model", 4, r"network design|fixed charge (?:network|flow)|survivable network"),
        ("link activation decisions", 3, r"open(?:ed|ing)?|activat(?:e|ed|ion)|build|install(?:ed)?|select(?:ed)?",
         r"arcs?|links?|edges?", r"fixed (?:costs?|charges?)|installation costs?|connectivity|shared capacit(?:y|ies)"),
    ),
    "network_flow": (
        ("named flow model", 3, r"(?:multi ?)?commodity flow|network flow|min(?:imum)? cost flow|max(?:imum)? flow|flow conservation|transshipment"),
        ("commodities on arcs", 3, r"commodit(?:y|ies)|shipments?|(?<!cash )flows?", r"arcs?|links?", r"capacit(?:y|ies)|capacitated|paths?|balances?"),
        ("origin and destination flow", 2, r"origins?|sources?", r"destinations?|sinks?", r"commodit(?:y|ies)|flows?|arc capacit(?:y|ies)"),
    ),
    "facility_location": (
        ("named location model", 3, r"facility location|warehouse location|plant location|hub location|p median|p center"),
        ("open facilities", 3, r"open(?:ed|ing)? facilit(?:y|ies)|open(?:ed|ing)? warehouses?|opening costs?|installed capacity"),
        ("facilities serving demand", 2, r"facilit(?:y|ies)|warehouses?|plants?", r"customers?|demand|shipments?|shipping costs?", r"open|closed|fixed costs?|locations?|assignments?"),
        ("site selection", 3, r"(?:selected|chosen|installed|built|opened|open) (?:stations?|sites?|facilities|hubs?|warehouses?|plants?)|selected to host"),
        ("hub or station siting", 3, r"hubs?|(?:service|charging|refuel(?:ing|ling)?|fuel|recharge) stations?",
         r"candidate sites?|hub locations?|sit(?:e|es|ing)|install\w*|establish\w*|locate|locating|(?<!half )open\w*|build\w*|placement|decide where"),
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
        ("named packing model", 3, r"bin packing|bin capacit(?:y|ies)|strip packing|rectangle packing|set packing|cutting stock|container loading|pallet loading"),
        ("items in containers", 3, r"items?|pieces?|rectangles?|boxes?|products?", r"bins?|containers?|pallets?|strips?", r"sizes?|dimensions?|capacit(?:y|ies)|pack(?:ed|ing)?|widths?"),
        ("nonoverlapping pieces", 2, r"non overlap|nonoverlap|overlap|placements?", r"rectangles?|boxes?|pieces?", r"widths?|heights?|dimensions?"),
    ),
    "knapsack": (
        ("named knapsack model", 3, r"knapsack"),
        ("submodular cardinality selection", 5, *SUBMODULAR_SELECTION),
        ("value under weight limit", 3, r"weights?|sizes?", ITEM_VALUE, r"capacit(?:y|ies)|weight limits?|weight budgets?"),
        ("chosen items", 2, selection("items?"), rf"weights?|{ITEM_VALUE}"),
    ),
    "adaptive_policy": (
        ("decisions conditioned on observations", 3, *OBSERVATION_POLICY),
    ),
    "graph": (
        ("disjoint cycles and chains", 3, *CYCLE_CHAINS),
        ("named graph model", 3, r"cliques?|vertex cover|independent set|graph colou?ring|steiner tree|spanning tree|max(?:imum)? cut|shortest path|dominating set"),
        ("colouring model", 3, COLOURING_FAMILY),
        ("colour witness", 2, r"(?:vertex|node) colou?rs?|colou?rs? (?:index |indices |labels? )?(?:of|for) (?:each |every |the |all )?(?:vertex|vertices|node|nodes)"),
        ("graph topology", 2, r"graphs?|vert(?:ex|ices)", r"edges?|adjacency|neighbors?", r"colors?|colours?|connected|components?|paths?|conflicts?|degrees?"),
    ),
    "inventory": (
        ("named inventory model", 3, r"inventory (?:control|planning|balance)|lot siz(?:e|ing)|economic order quantity|order up to|base stock|reorder point"),
        ("port stocks coupled to sailing and transfer choices", 4, *MARITIME_INVENTORY_ROUTING),
        ("named maritime inventory model", 4, *NAMED_MARITIME),
        ("stock across periods", 3, r"inventor(?:y|ies)|stocks?", r"periods?|days?|weeks?|months?", r"replenish\w*|demand|production|orders?"),
        ("holding and shortages", 2, r"holding costs?|backlogs?|back orders?|backorders?|safety stocks?", r"inventor(?:y|ies)|stocks?|demand"),
        ("retail stock decisions", 2, r"retail(?:ers?| stores?)|stores?|products?", r"stocks?|inventor(?:y|ies)|replenish\w*",
         r"orders?|demand|prices?|sales|stockouts?"),
    ),
    "linear": (
        ("continuous quadratic portfolio", 4, r"continuous (?:variables?|weights?|quadratic)|portfolio weights?",
         r"convex quadratic|positive semidefinite|covariance matrix|minimum variance"),
        ("linear model", 3, r"linear program(?:s|ming)?|linear optimization|linear objective|continuous variables|repeated lp solves?|sequence of related lps"),
        ("matrix model", 2, r"constraint matrix|coefficient matrix|objective coefficients", r"constraints?|bounds?|cost vector|right hand side"),
    ),
    "integer": (
        ("integer model", 3, r"mixed integer|integer program(?:ming)?|integer optimization|milp|mip|ilp|binary variables?|integer variables?"),
        ("discrete decision variables", 2, r"binary|integers?|integrality", r"variable(?:s| values)|decision variables?|variable types?"),
        ("set covering model", 3, SET_COVERING),
        ("binary subset model", 3, r"binary (?:selection|quadratic program(?:ming)?)|quadratic (?:unconstrained )?binary optimization|qubo"),
    ),
}

EXPLICIT_ROBUST = r"robust optimization|robust (?:model|solution|feasibility|constraints?)|uncertainty sets?"

FEATURES = {
    "time_windows": (r"time windows?|windows? at (?:all )?stops",),
    "pickup_delivery": (r"pick\s?ups?|collect (?:goods|parcels|passengers|loads)", r"deliver(?:y|ies)|drop(?:s| offs?)?"),
    "heterogeneous_fleet": (r"heterogeneous (?:vehicle )?fleet|(?:multiple|different) vehicle types?|different vehicle capacit(?:y|ies)|vehicle (?:specific|dependent) (?:costs?|capacit(?:y|ies))",),
    "required_edges": (r"required (?:edges?|arcs?|links?)|(?:capacitated )?arc routing|serve (?:each|all) (?:edges?|arcs?)|edge demands?",),
    "robust": (EXPLICIT_ROBUST + r"|worst case",),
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
    "multidimensional": (r"multi dimensional|multidimensional|multiple (?:dimensions?|capacity dimensions?|capacity constraints?)",),
    "optional_jobs": (r"optional (?:jobs?|tasks?|operations?)|rejected (?:jobs?|tasks?)|select a subset of jobs",),
    "nonidentical_machines": (r"unrelated (?:parallel )?machines?|non identical machines?|nonidentical machines?|machine dependent (?:durations?|processing times?)",),
    "setup_times": (r"setup times?|changeover times?|sequence dependent setups?",),
    "release_dates": (r"release dates?|release times?|ready times?",),
    "machine_eligibility": (r"machine eligibility|eligible machines?|allowed machines?|flexible job shop|alternative machines?|machine alternatives",),
    "load_balance": (r"load balanc(?:e|ing)|(?:load|workload) deviations?|balanced workloads?",),
    "weighted_tardiness": (r"weighted tardiness|tardiness penalties|tardiness weights",),
    "job_shop": (r"job shop",),
    "duty_partition": (r"duty partition|set partitioning over (?:a )?(?:given |supplied )?(?:crew )?duties",),
}

# Alternatives describe the same decision structure in prose or data fields.
STRUCTURAL_FEATURES = {
    "resource_provisioning": (RESOURCE_PROVISIONING, NAMED_PROVISIONING),
    "submodular_selection": (SUBMODULAR_SELECTION,),
    "maritime_inventory_routing": (MARITIME_INVENTORY_ROUTING, NAMED_MARITIME),
    "checkpointed_jobs": (STAGED_JOBS,),
    "charging_duties": (VEHICLE_DUTIES,),
    "cycle_chain_packing": (CYCLE_CHAINS,),
    "batch_processing": (
        (r"batch processing|batch machines?|batch furnaces?|batch ovens?|batch reactors?|parallel batch",),
        (TIMED_LOTS[0], rf"{TIMED_LOTS[1]}|machines?", TIMED_LOTS[2], r"batch capacit(?:y|ies)|schedul\w* batches|share a recipe|lots? (?:per|in a) batch"),
    ),
    "reentrant_processing": (
        (r"re ?entrant (?:processing|manufacturing|flow shop|job shop|scheduling|routes?)",),
        (r"same (?:furnaces?|ovens?|machines?|resources?) (?:serve|process|handle|are used for) (?:both|multiple|repeated) (?:visits?|passes?|stages?)",),
    ),
    "buffered_activities": (
        (r"buffer(?:ed|ing)?|storage", r"add(?:ed|s)? (?:its )?data|data (?:produced|generated)",
         r"transmi\w*|downlinks?", r"at (?:contact |activity |operation )?completion|at the end"),
    ),
    "time_dependent_travel": (
        (r"time dependent (?:travel|traversal|journey) times?",),
        (r"(?:truck|vehicle) (?:depart\w*|departure)|departure times?", r"traversal (?:intervals?|times?)|travel times?",
         r"road closures?|roads? (?:are closed|have closures?)|closure intervals?|slowdowns?|slowdown start"),
    ),
    "robust_capacity": (
        (r"robust (?:vehicle |route )?(?:capacity|load)(?: constraints?)?",),
        (r"(?:worst case|maximum possible) (?:route |vehicle )?(?:demands?|loads?)", r"capacit(?:y|ies)"),
        (r"demand (?:uncertainty|scenarios?|deviations?)|uncertain (?:customer )?demands?",
         r"capacity (?:must hold|constraints? must hold) (?:in|for) (?:all|every|each)"),
    ),
    "budgeted_uncertainty": (
        (r"budgeted (?:demand )?uncertainty|budget of uncertainty|uncertainty budget",),
        (r"gamma", r"(?:coefficient|demand) deviations?"),
    ),
    "budgeted_rows": (
        (r"budgeted (?:robust )?(?:rows?|coefficients?|constraints?)",),
        (r"(?:coefficient|row) deviations?|uncertain (?:row |constraint )?coefficients?",
         r"uncertainty budgets?|budgeted uncertainty|gamma"),
    ),
    "demand_scenarios": ((r"(?:customer )?demand scenarios?|scenario demands?",),),
    "travel_uncertainty": ((r"uncertain travel (?:times?|costs?)|travel (?:time |cost )?uncertainty|travel (?:time |cost )?scenarios?|travel (?:times?|costs?) (?:is|are) uncertain",),),
    "unrecognized_uncertainty": (
        (r"distributionally robust|ellipsoidal uncertainty|chance constraints?|correlated uncertainty|interval uncertainty",),
    ),
    "parallel_machines": ((r"parallel (?:machines?|processors?)",),
                          (r"identical (?:machines?|processors?)", r"assign|schedule|processing times?")),
    "weighted_completion": ((r"weighted (?:job )?completion (?:times?|objective)|sum of (?:the )?weighted completion",),),
    "makespan": ((r"makespan|maximum completion time|time to finish all jobs",),),
    "project_scheduling": (
        (r"project schedul\w+|rcpsp|resource constrained project",),
        (r"project (?:activities|tasks)|project durations?", r"precedence|predecessors?|finish to start"),
    ),
    "multimode": ((r"multi mode|multimode|execution modes?|activity modes?|modes per activity",),),
    "resource_calendar": ((r"resource calendars?|calendar capacities|period specific (?:resource )?capacit(?:y|ies)|varying resource capacit(?:y|ies)",),),
    "project_delay": ((r"total project delay|sum of (?:the )?project (?:completion )?delays?|delays? (?:above|beyond) (?:the )?critical paths?",),),
    "load_deviation": ((r"normalized euclidean norm|relative (?:rms|root mean square)|coefficient of variation",
                        r"(?:machine )?loads?|workloads?"),),
    "period_resource_budget": (
        (r"partially renewable resources?",),
        (r"(?:total )?(?:resource )?(?:consumption|usage) budgets?", r"specified periods?|resource periods?|sets? of periods?"),
    ),
    "renewable_resources": ((r"renewable (?:resources?|capacit(?:y|ies))",),),
    "machine_downtime": ((r"machine downtime|machine (?:outages?|blackouts?|unavailability|calendars?)|maintenance windows?",),),
    "unsupported_scheduling_objective": (
        (r"(?:minimi[sz]e|objective is|objective) (?:the )?(?:(?:total |maximum )?tardiness|(?:total |maximum |weighted )?(?:lateness|earliness|flow time|operating cost|energy consumption|number of late jobs))",),
    ),
    "shift_roster": (
        (r"shift roster|shift rostering", r"workers?|employees?|staff(?:ing)?|coverage|demand"),
        (r"assign(?:ing|ment)? (?:[a-z]+ ){0,4}(?:workers?|employees?|staff|technicians?) (?:[a-z]+ ){0,3}shifts?",
         r"coverage|staffing requirements?|shift demands?|cover (?:each|every|all)"),
        (r"shift (?:demands?|coverage|requirements?)", r"worker availability|eligible workers?|employee availability"),
    ),
    "nurse_roster": (
        (r"nurse (?:rostering|roster|scheduling)", r"shifts?|staffing|coverage|demand"),
        (r"nurses?", r"assign(?:ing|ment)?|roster(?:ing)?", r"shift (?:coverage|requirements?|demands?)|cover (?:each|every|all) shift"),
    ),
    "binary_selection": (
        (r"binary selection|selected items?|(?:choose|select) (?:a )?subset of items", r"profits?|values?|rewards?|weights?|conflicts?|capacity"),
        (r"(?:choose|select) items?|knapsack", r"profits?|values?|rewards?|weights?"),
        (r"binary (?:decision )?variables?", r"pairwise (?:profits?|bonuses?)|quadratic (?:profits?|objective)"),
    ),
    "conflicts": (
        (r"(?:item|pairwise) conflicts?|conflict (?:pairs?|edges?|graph|matrix|constraints?)|incompatible (?:pairs?|items?)|mutually exclusive",),
        (r"conflicts?", r"cannot (?:both be|be jointly)|at most one|selected together"),
    ),
    "independent_set": ((r"(?:maximum|weighted|select|find|choose) (?:weight )?(?:an? )?independent set|independent set problem",),),
    "clique": ((r"(?:maximum|weighted|select|find|choose) (?:weight )?(?:an? )?clique|clique problem",),),
    "graph_coloring": ((COLOURING_MODEL, COLOUR_COUNT), (COLOURING_RULE, COLOUR_COUNT)),
    "colouring_variant": (
        (r"(?:selective|partition|sum|bandwidth|equitable|list|edge|total|weighted|max|fractional|defective|robust|circular"
         r"|harmonious|interval|bounded|capacitated|multi|acyclic|star|distance [0-9a-z]+|hypergraph|grundy|achromatic"
         r"|complete|b|improper|balanced|fair|injective|radio|strong|conflict free|generali[sz]ed) (?:vertex |graph |node )?colou?ring"
         r"|multicolou?ring|pre ?colou?r\w*|chromatic index|achromatic number|grundy number|l [0-9] [0-9] labell?ing",),
        (r"colou?r\w*", r"(?:vertex|node) weights?|weights? (?:of|on) (?:the |each |every )?(?:vertex|vertices|node|nodes)"
         r"|(?:each|every) (?:vertex|node) has an? (?:weight|cost)|(?:weight|cost) of (?:a |each |every |the )?colou?r(?: class)?"
         r"|colou?r class (?:weights?|costs?)|colou?r costs?|colou?r [a-z] costs?|costs? (?:of|for) colou?ring"
         r"|(?:edge|conflict|colou?r) penalt(?:y|ies)|penalt(?:y|ies) (?:for|on|of|per) (?:each |every |an? )?(?:edges?|conflicts?|colou?rs?)"),
        (r"colou?r\w*", r"(?:exactly )?one (?:vertex|node) (?:from|per|of|in) (?:each|every|a) (?:cluster|partition|part|subset|group|component)"
         r"|clusters? of (?:vertices|nodes)|(?:vertices|nodes) are partitioned into (?:[a-z0-9]+ )?(?:clusters|groups|parts|subsets|partitions)"),
        (r"colou?r\w*", r"minimi[sz]\w* (?:the )?(?:total )?(?:number|count) of (?:monochromatic|conflicting|bad|violated) edges"
         r"|minimi[sz]\w* (?:the )?(?:total )?(?:number of )?(?:colou?r )?conflicts|edges whose (?:two )?endpoints (?:share|have|receive|get) the same colou?r"
         r"|(?:fixed|given) number of colou?rs|number of colou?rs (?:k )?is (?:fixed|given)"),
        (r"colou?r\w*", r"(?:own|its|their) (?:list|set|subset) of (?:allowed |admissible |available |permitted )?colou?rs"
         r"|lists? of (?:allowed|admissible|available|permitted) colou?rs|admissible colou?rs?|forbidden colou?rs?"),
        (r"colou?r\w*", r"differ(?:s|ing)? by at least|(?:distance|separation|span) between colou?rs|sum of (?:the |all )?colou?rs"
         r"|hyper ?edges?|hypergraph|complement(?:ary)? graph|distance (?:at most )?(?:2|two)|(?:every|each|any) (?:cycle|path)"
         r"|maximi[sz]\w* (?:the )?(?:total )?(?:number of )?(?:distinct )?colou?rs|(?:maximum|largest) (?:possible )?number of colou?rs"
         r"|at most [a-z0-9]+ neighbou?rs"),
        (r"colou?r\w*", r"colou?r class(?:es)? (?:sizes?|capacit(?:y|ies)|cardinalit(?:y|ies))|sizes? of (?:the |any |each )?(?:two )?colou?r classes"
         r"|colou?r class(?:es)? (?:[a-z]+ ){0,3}(?:at most|no more than|differ)"
         r"|(?:at most|no more than) [a-z0-9]+ (?:vertices|nodes) (?:per|of each|with the same|in each|in any) colou?r"
         r"|(?:used by|assigned to) at most [a-z0-9]+ (?:vertices|nodes)"),
    ),
    "bin_packing": ((r"bin packing|fewest bins|minimum number of bins",),
                    (r"bin capacit(?:y|ies)", r"item sizes?|piece sizes?")),
    "geometric_packing": (
        (r"(?:rectangle|geometric|two dimensional|three dimensional|[23] ?d|strip) (?:bin )?packing",),
        (r"rectangles?|boxes?", r"widths?|heights?|dimensions?", r"placements?|rotation|overlap|non overlap|nonoverlap"),
    ),
    "quadratic": ((r"quadratic (?:binary|unconstrained binary|objective|profits?|rewards?|selection|knapsack|program(?:ming)?)|pairwise (?:profits?|bonuses?)|qubo",),),
    "binary": ((r"binary (?:decision |selection )?variables?|binary (?:selection|optimization|quadratic program(?:ming)?)|qubo",),),
    "fractional_selection": ((r"fractional knapsack|continuous (?:selection|knapsack)|fractions of items",),),
    "nonlinear": (
        (r"nonlinear (?:constraints?|programs?|programming)|cubic (?:objective|terms)|continuous quadratic|higher order terms",),
        (r"continuous variables?", r"quadratic objective"),
    ),
    "set_packing": ((r"set packing|pairwise disjoint (?:sets?|subsets?)",),),
    "generalized_assignment": ((r"generalized assignment",),),
    "bin_dependent_loads": ((r"(?:bin|agent|worker) (?:dependent|specific) (?:loads?|weights?|resource use|consumption|sizes?|processing times?)",),),
    "two_stage": ((r"two stage (?:stochastic|program(?:ming)?|optimization|model|recourse)|first stage decisions?", r"second stage|recourse"),),
    "continuous_recourse": (
        (r"continuous recourse|linear recourse|second stage (?:continuous|linear) (?:variables?|flows?|program|decisions?)",),
    ),
    "integer_recourse": (
        (r"(?:integer|binary|discrete) recourse|second stage (?:integer|binary|discrete) (?:variables?|decisions?|program)",),
    ),
    "exact_partition": (
        (r"exact cover|set partitioning",),
        (r"cover(?:s|ed|ing)? (?:[a-z]+ ){0,5}exactly once|covered by exactly one",),
    ),
    "split_demands": (
        (r"split (?:customer )?demands?|split deliver(?:y|ies)|splittable (?:customer )?demands?",),
        (r"(?:customer )?demands? (?:may|can) be split",),
    ),
    "paired_pickup_delivery": (
        (r"paired pickup(?: and)? deliver(?:y|ies)|dial a ride|pick up and deliver pairs?",),
    ),
    "repeated_lp": (
        (r"repeated (?:linear programs?|lp solves?|lps)|sequence of (?:related )?(?:linear programs?|lp solves?|lps)|lp basis reuse",),
        (r"linear programs?|lp solves?", r"same (?:constraint|coefficient) matrix|changing right hand sides"),
    ),
}


SOURCE_WEIGHTS = {"statement": 4, "input_schema": 3, "output_schema": 3, "instances": 2, "checker": 1}
GENERIC = {"integer", "linear"}
# A network design model routes flow on the links it selects. Its flow
# evidence supports the design family instead of competing with it.
SUBSUMED = {"network_design": {"network_flow"}}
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
NEGATION = re.compile(
    r"\b(?:no(?! longer| more than| limit)|without|ignore[sd]?|(?:is|are|do|does|will|must|need) not) "
    r"(?:any |the )?(?:(?!and |or |but |instead |with )[a-z]+ ){0,3}$"
)
# These names occur in texts that only set a problem apart from them. Besides the general
# negation, only articles and a few adjectives may stand between the contrast and the name,
# so "non-negative submodular" stays a submodular task.
CONTRASTED = re.compile(
    NEGATION.pattern + r"|\bnon $|\b(?:not|unlike|contrast (?:to|with)|compared (?:to|with)|instead of|opposed to|(?:rather|other) than|neither|nor"
    r"|(?:differs?|different) from) (?:(?:in|a|an|the|be|necessarily|well|known|classical?|standard|usual|related) ){0,5}$|\bspecial case of an? $"
)
CONTRASTED_TERMS = {NAMED_PROVISIONING[0], SUBMODULAR_SELECTION[0], NAMED_MARITIME[0]}
POST_CONTRAST = re.compile(r"^ (?:is|are) (?:a |an )?(?:different|another|separate|not (?:considered|addressed|modell?ed|studied|solved))\b")
POST_NEGATION = re.compile(r"^ (?:is |are )?(?:not (?:required|allowed|present|used|supported)|excluded|ignored)\b")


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


SCHEMA_TEXT_LIMIT = 60_000
SCHEMA_DEPTH = 6
SCHEMA_NODES = 500
SCHEMA_KEYS = 100
SCHEMA_IGNORED_FIELDS = METADATA | {"objective", "task id", "problem id", "instance id",
                                    "answer", "reference answer"}
ENTITIES = {"jobs", "tasks", "activities", "operations", "projects"}
NUMBER = {"number", "integer"}
INDEX = {"integer", "string"}
RESOURCE_FIELDS = {"resources", "renewable resources", "resource capacities"}
DURATION_FIELDS = {"duration", "durations", "processing time"}
PREDECESSOR_FIELDS = {"predecessors", "predecessor ids", "preceding tasks"}
DEMAND_FIELDS = {"demands", "resource demands", "resource requirements"}
START_FIELDS = {"start", "start time", "start times"}
MACHINE_FIELDS = {"machine", "machine id", "assigned machine", "machine choice"}


def schema_documents(*values):
    """Decode bounded JSON documents and retain their prose representations."""
    documents = []
    for value in values:
        if isinstance(value, str) and value[:SCHEMA_TEXT_LIMIT].lstrip().startswith(("{", "[")):
            if len(value) > SCHEMA_TEXT_LIMIT:
                # Too long to decode: keep a bounded prose sample, as before.
                documents.append(value[:SCHEMA_TEXT_LIMIT])
                continue
            try:
                value = json.loads(value)
            except (ValueError, RecursionError):
                continue
        if isinstance(value, (dict, str)):
            documents.append(value)
    return documents


def schema_fields(document):
    """Collect properties outside alternative branches and reference targets.

    Paths contain [] at array item boundaries and * at keyed map boundaries.
    Identity checks are ancestry-local so shared declarations can still occur
    at two different paths. Unsupported branches cannot contribute evidence.
    """
    fields = {}
    terms = set()
    pending = deque([(document, (), False, frozenset(), 0)])
    for _ in range(SCHEMA_NODES):
        if not pending:
            break
        node, path, required, ancestors, depth = pending.popleft()
        if not isinstance(node, dict) or id(node) in ancestors:
            continue
        ancestors = ancestors | {id(node)}
        description = node.get("description")
        units = node.get("units", node.get("unit"))
        description = description[:1000] if isinstance(description, str) else ""
        units = units[:80] if isinstance(units, str) else ""
        kind = node.get("type")
        kind = kind if isinstance(kind, str) else ""
        parent_types = {
            "object" if isinstance(node.get("properties"), dict) else "",
            "array" if isinstance(node.get("items"), dict) else "",
        }
        if not kind and len(parent_types - {""}) == 1:
            kind = next(iter(parent_types - {""}))
        fields[path] = {"type": kind, "required": required, "units": units,
                        "description": description}
        terms.update(fragments(description, strings=True))
        if depth == SCHEMA_DEPTH or "$ref" in node:
            continue
        properties = node.get("properties")
        if isinstance(properties, dict):
            required_keys = node.get("required")
            required_keys = ({key for key in required_keys[:SCHEMA_KEYS] if isinstance(key, str)}
                             if isinstance(required_keys, list) else set())
            for key in sorted(key for key in properties if isinstance(key, str))[:SCHEMA_KEYS]:
                label = normalize(key[:100])
                child = properties[key]
                if label and label not in SCHEMA_IGNORED_FIELDS and isinstance(child, dict):
                    terms.add(label)
                    pending.append((child, (*path, label), key in required_keys, ancestors, depth + 1))
        if kind == "array" and isinstance(node.get("items"), dict):
            pending.append((node["items"], (*path, "[]"), required, ancestors, depth + 1))
        if kind == "object" and isinstance(node.get("additionalProperties"), dict):
            pending.append((node["additionalProperties"], (*path, "*"), required, ancestors, depth + 1))
    return fields, terms


def scheduling_schema_signal(fields, source, statement):
    """Find a typed scheduling relationship within one schema document."""
    def usable(path, types):
        field = fields.get(path)
        if field is None or field["type"] not in types:
            return False
        role = path[:-1] if path[-1] in {"[]", "*"} else path
        role_term = re.escape(role[-1])
        if role[-1] in PREDECESSOR_FIELDS:
            role_term += r"|predecessors?|precedence(?: constraints?)?"
        term = re.compile(r"\b(?:" + role_term + r")\b")
        for sample in (statement, normalize(field["description"]), normalize(fields[role]["description"])):
            if term.search(sample) and not present(term, sample):
                return False
        return True

    def children(path, labels, types, suffix=()):
        return [(*path, label, *suffix) for label in sorted(labels)
                if usable((*path, label, *suffix), types)]

    def evidence(signal, paths):
        return signal, [{"path": list(path), **{k: fields[path][k]
                                                for k in ("type", "required", "units")}} for path in paths]

    for item in fields:
        if len(item) < 2 or item[-2] not in ENTITIES or item[-1] not in {"[]", "*"}:
            continue
        if source == "output_schema":
            starts = children(item, START_FIELDS, NUMBER)
            machines = children(item, MACHINE_FIELDS, INDEX)
            if starts and machines:
                return evidence("job-indexed start times and machine choices", [starts[0], machines[0]])
            continue

        durations = children(item, DURATION_FIELDS, NUMBER)
        predecessors = children(item, PREDECESSOR_FIELDS, INDEX, ("[]",))
        if durations and predecessors:
            return evidence("task durations and predecessors", [durations[0], predecessors[0]])
        resources = children(item[:-2], RESOURCE_FIELDS, NUMBER, ("*",))
        for label in sorted(RESOURCE_FIELDS):
            resource = (*item[:-2], label, "[]")
            capacities = children(resource, {"capacity"}, NUMBER)
            names = children(resource, {"name", "resource", "resource id"}, INDEX)
            if capacities and names:
                resources = [*capacities, *names]
                break
        demands = children(item, DEMAND_FIELDS, NUMBER, ("*",))
        if durations and demands and resources:
            return evidence("task durations and named resource demands", [durations[0], demands[0], *resources])
        mode_demands = children((*item, "modes", "[]"), DEMAND_FIELDS, NUMBER, ("*",))
        if mode_demands and resources:
            return evidence("project modes and resource capacities", [mode_demands[0], *resources])
        processing = children(item, {"processing times by machine", "machine processing times",
                                     "processing times"}, NUMBER, ("*",))
        assignments = children(item, MACHINE_FIELDS, INDEX)
        if processing and assignments:
            return evidence("machine-indexed processing times and assignments", [processing[0], assignments[0]])
    return None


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


CONTRASTED_PATTERNS = {pattern.pattern for pattern in patterns(CONTRASTED_TERMS)}


FAMILY_RULES = {
    family: [(signal, strength, patterns(terms)) for signal, strength, *terms in rules]
    for family, rules in FAMILIES.items()
}
KNAPSACK_CONTEXT = patterns((
    rf"knapsacks?|{selection(THINGS)}"
    rf"|{THINGS} (?:of [a-z]+ )?(?:with|have|has|(?:are |is )?described by) (?:[a-z]+ ){{0,3}}{WEIGHT_AND_VALUE}"
    rf"|{WEIGHT_AND_VALUE} (?:for|of) (?:[a-z0-9]+ ){{0,2}}{THINGS}",))[0]
# Records with their own weight and value, such as items[].weight and items[].value.
RECORD_LIST = re.compile(rf"\b{THINGS}\.\[\]$")
RECORD_WEIGHT, RECORD_VALUE = {"weight", "size"}, {"value", "profit", "reward"}

# Time windows and stochastic data can each be expressed directly or by paired fields.
FEATURE_RULES = {name: (patterns(terms),) for name, terms in FEATURES.items()}
FEATURE_RULES["time_windows"] += (patterns((r"earliest (?:time|start|arrival)", r"latest (?:time|start|arrival)")),)
FEATURE_RULES["stochastic"] += (patterns((r"scenarios?", r"probabilit(?:y|ies)|expected (?:cost|profit|objective)")),)
# The line models need known task times which are the same at every station, and equal station capacities. Any sign of
# something else becomes a feature that they do not support. Too many signs only cost one suggestion.
IRREGULAR_STATIONS = patterns((
    EXPLICIT_ROBUST + r"|robust\w*|uncertain\w*|scenarios?|stochastic|random\w*|distributions?|realizations?"
    r"|varian\w*|probabilit\w*|estimat\w*|optimistic|pessimistic|intervals?|ranges? of|(?:time|duration) ranges?"
    r"|nominal (?:(?:task|processing) )?(?:times?|durations?|values?)|gamma|deviat\w*|variab\w*|var(?:y|ies|ying)"
    r"|fluctuat\w*|increases?|longer|longest|lower and (?:an )?upper|maximal (?:times?|durations?|values?)|overruns?"
    r"|disturbances?|delays?|breakdowns?|depend(?:s|ing)? on (?:the |its |their )?(?:work ?)?stations?"
    r"|(?:times?|durations?) (?:per|by|for each) (?:task and )?(?:work ?)?stations?|efficiency factors?|faster|slower"
    r"|calendars|maintenance|shut|available times?|parallel (?:work ?)?stations?",
))[0]
LINE_FEATURES = {"ordered_stations", "fixed_station_count", "fixed_cycle_time"}
SHOPS = patterns((r"(?:job|flow|open) shops?|parallel machines?",))[0]
FEATURE_RULES.update({
    name: tuple(patterns(terms) for terms in alternatives)
    for name, alternatives in (STRUCTURAL_FEATURES | SCHEDULING_FEATURES).items()
})
FEATURE_RULES["duty_partition"] += (
    patterns((r"(?:supplied|given|enumerated|candidate|selected) (?:driver |crew |staff )?duties",
              FAMILIES["exact_cover"][1][2])),
)
SHARED_FACILITY_RECOURSE = patterns((
    r"shared (?:set of )?(?:open facilities|facility openings)|same (?:set of )?facilities",
    r"across (?:all )?scenarios|(?:for|in|per) (?:all |every |each )?scenarios?",
    r"(?:probability weighted|expected) (?:sum of )?(?:shipping|transportation) costs?",
))
SCENARIO_SHIPMENTS = patterns((r"continuous (?:shipments?|flows?)", r"scenarios?"))
PICKUP, DELIVERY = FEATURES["pickup_delivery"]
SEPARATE = r"(?:different|separate) (?:vehicles|trucks|routes)"
PAIR = rf"(?:{PICKUP}) (?:[a-z]+ ){{0,8}}(?:{DELIVERY})|(?:{DELIVERY}) (?:[a-z]+ ){{0,8}}(?:{PICKUP})"
FEATURE_RULES["separate_pickup_delivery"] = (
    patterns((r"(?:separate|independent) pickup(?: and)? deliver(?:y|ies)",)),
    patterns((rf"(?:{PAIR}) (?:[a-z]+ ){{0,18}}{SEPARATE}",)),
)
SAME_VEHICLE = patterns((rf"(?:{PAIR}) (?:[a-z]+ ){{0,8}}(?:must|required to) (?:[a-z]+ ){{0,6}}(?:same|single) (?:vehicle|truck|route)",))[0]
PAIRED_REQUESTS = patterns((r"paired (?:pickups?|deliveries|requests?)",))[0]
ROUTING_UNCERTAIN = patterns((
    r"uncertain(?:ty)?|random (?:customer )?demands?|random travel (?:times?|costs?)",
))[0]
EXPLICIT_RELEASE = patterns((r"release (?:dates?|times?)",))[0]
DUE_TIME = patterns((r"due (?:dates?|times?)|window (?:close|end)|latest (?:starts?|arrivals?)",))[0]
VISIT_GROUPS = patterns((
    r"(?:exactly |select |visit |choose )one (?:of |from )(?:the |a )?(?:set|group) of (?:locations?|customers?|stops?|sites?|nodes?)",
    r"(?:exactly |select |visit |choose )one (?:location|customer|stop|site|node) (?:in|from|per) (?:each|every|a) (?:set|group|cluster)",
    r"exactly one (?:of |from )(?:the |a )?(?:alternative|candidate) (?:locations?|customers?|stops?|sites?|nodes?)",
    r"generalized (?:travel(?:l)?ing salesman|tsp|vehicle routing)",
))
PERIOD_ROUTING = patterns((
    r"periodic (?:visits?|(?:vehicle )?routing)|periods|(?:each|every|per|across|multiple) periods?|inventor(?:y|ies)|replenish\w*",
))
ROUTING_CONSTRAINTS = {
    "paired_visits": patterns((
        r"paired (?:customers?|stops?|visits?)|(?:customer|visit|stop) pairs? (?:must|on|with)",
    )),
    "production_setups": patterns((r"production set ?ups?|set ?up costs? (?:for|of) production",)),
    "multi_plant": patterns((r"(?:multiple|several|different) (?:production )?plants?|multi plant",)),
    "maritime_travel_times": patterns((r"maritime|sailing (?:times?|speeds?)|vessel travel times?",)),
    "route_queue_policy": patterns((r"lifo|fifo|last in first out|first in first out",)),
    "individual_ride_limits": patterns((
        r"(?:individual|per request|request specific|passenger specific|different) (?:maximum )?ride (?:time|duration|limits?)",
        r"ride (?:time |duration )?limits? (?:per|for each|vary by) (?:request|passenger)",
    )),
    "asymmetric_costs": patterns((r"asymmetric (?:costs?|distances?|distance matrix|travel (?:times?|costs?))",)),
    "euclidean_travel": patterns((r"euclidean (?:distances?|costs?|travel|geometry)",)),
}
SCHEDULING_DISCRIMINATORS = {
    name: FEATURE_RULES[name]
    for strategy in SCHEDULING_STRATEGIES for name in strategy.requires
}

# Each specialist needs independent evidence about the decisions, state
# transition and costs. A checker can corroborate the family but cannot
# establish this contract by itself.
DISPATCH_MODELS = {
    "perishable_scenario_tree": (
        "inventory",
        (
            r"scenario tree|branching demand|demand (?:tree|histor(?:y|ies)|paths?)|alternative demand outcomes?|contingent order plans?",
            r"fefo|first expir\w+ first out|earliest expi\w+|oldest (?:stock|lots?|units?) first",
            r"perish\w+|shelf life|remaining (?:shelf life|lives|life)|age (?:buckets?|classes?)",
            r"supplier (?:activat\w+|fees?|fixed charges?|(?:order )?setups?)|fee once|(?:suppliers?|vendors?) (?:rebates?|discounts?)",
            r"suppliers?|vendors?",
            r"regular (?:orders?|deliver\w+|capacity)|replenish\w+|procurement",
        ),
        {
            "input_schema": ("days", "demand", "items.[].initial", "items.[].lead",
                             "suppliers.[].fee", "suppliers.[].threshold", "suppliers.[].rebate",
                             "cold capacity", "regular capacity", "express capacity", "express days"),
            "output_schema": ("regular", "express"),
        },
        "Branching replenishment decisions, expiry-ordered stock and supplier activation",
    ),
    "fixed_route_shuttle": (
        "scheduling",
        (
            r"preselect\w* routes?|predefined routes?|prescribed routes?|fixed routes?|route (?:catalogue|catalog|menu)|catalog(?:ue)? of routes?",
            r"(?:passengers?|riders?) (?:[a-z]+ ){0,5}(?:board\w*|release[sd]?|arriv\w+)|(?:train|passenger) (?:arrival|release)s?|arrivals? (?:at the station|records?)",
            r"depart\w+|dispatch\w*",
            r"return\w* (?:after|to|time)|available again|trip durations?|fixed duration",
            r"wait\w* (?:and|for)|wait(?:ing)? (?:passenger|times?|minutes?)|wait weight",
        ),
        {
            "input_schema": ("fleet size", "capacity", "last departure", "arrivals.[].time", "arrivals.[].counts",
                             "routes.[].stops", "routes.[].ride times", "routes.[].duration",
                             "wait weight", "ride weight"),
            "output_schema": ("trips.[].vehicle", "trips.[].departure", "trips.[].route", "trips.[].board"),
        },
        "Fixed route trips, batch release and reusable vehicle intervals",
    ),
}
DISPATCH_CONFLICTS = {
    "perishable_scenario_tree": patterns((r"latest expi\w+ first|newest (?:stock|lots?|units?) first",)),
    "fixed_route_shuttle": patterns((
        r"(?:choos\w+|decid\w+|optimiz\w+) (?:the )?(?:stop|visit|customer) (?:order|sequence)",
        r"(?:reorder|permut)\w* (?:the )?(?:stops?|visits?|customers?)",
    )),
}


def present(pattern, content):
    contrasted = pattern.pattern in CONTRASTED_PATTERNS
    before = CONTRASTED if contrasted else NEGATION
    for match in pattern.finditer(content):
        prefix = content[max(0, match.start() - (80 if contrasted else 40)):match.start()]
        rest = content[match.end():]
        if (not before.search(prefix) and not POST_NEGATION.match(rest)
                and not (contrasted and POST_CONTRAST.match(rest))):
            return True
    return False


def detected_features(rules, content):
    return {name for name, alternatives in rules.items()
            if any(all(present(term, content) for term in terms) for terms in alternatives)}


def record_paths(data):
    """Collect bounded paths in a compact schema or concrete input."""
    paths = set()
    pending = deque([(data, ())])
    for _ in range(SCHEMA_NODES):
        if not pending:
            break
        node, path = pending.popleft()
        if len(path) == SCHEMA_DEPTH:
            continue
        if isinstance(node, dict):
            for key in sorted(node)[:SCHEMA_KEYS]:
                label = normalize(key[:100])
                if label and label not in SCHEMA_IGNORED_FIELDS and node[key] is not False:
                    child = (*path, label)
                    paths.add(".".join(child))
                    pending.append((node[key], child))
        elif isinstance(node, list):
            pending.extend((child, (*path, "[]")) for child in node[:4])
    return paths


def weighted_records(paths):
    """Whether one record in a list of things holds both a weight and a value. Jobs and shipments have them too."""
    fields = {}
    for path in paths:
        record, _, field = path.rpartition(".")
        if RECORD_LIST.search(record):
            fields.setdefault(record, set()).add(field)
    return any(names & RECORD_WEIGHT and names & RECORD_VALUE for names in fields.values())


def dispatch_signals(content, field_paths):
    """Match complete prose or a field contract with domain corroboration."""
    prose = " | ".join(content[source] for source in ("statement", "input_schema", "output_schema"))
    for feature, (family, terms, fields, signal) in DISPATCH_MODELS.items():
        if any(present(term, prose) for term in DISPATCH_CONFLICTS[feature]):
            continue
        wording = patterns(terms)
        fields = {**fields, "instances": fields["input_schema"]}
        supports = {
            source for source, required in fields.items()
            if any(set(required).issubset(paths) for paths in field_paths.get(source, ()))
        }
        if all(present(term, prose) for term in wording):
            supports.update(source for source in ("statement", "input_schema", "output_schema")
                            if any(present(term, content[source]) for term in wording))
        elif supports.intersection(("input_schema", "instances")):
            # A matching input signature still needs an output contract or
            # prose identifying the decision structure.
            if "output_schema" not in supports and not present(wording[0], prose):
                continue
            if present(wording[0], content["statement"]):
                supports.add("statement")
        else:
            continue
        yield feature, family, signal, supports


def classify(task: dict, instances: list[dict], checker: str) -> dict:
    """Return a ranked, JSON-ready explanation, using only the public evidence."""
    instance_keys = set()
    for instance in instances:
        instance_keys.update(fragments(instance, strings=False))
    statement_terms = fragments(task.get("statement"), strings=True)
    sources = {"statement": statement_terms}
    field_paths = {"instances": [record_paths(instance) for instance in instances[:4]]}
    structured_signals = {}
    structured_sources = set()
    for source in ("input_schema", "output_schema"):
        values = [task.get(source)]
        if source == "output_schema":
            values.append(task.get("output_json_schema"))
        terms = set()
        paths = []
        for document in schema_documents(*values):
            if isinstance(document, dict):
                structured_sources.add(source)
                fields, schema_terms = schema_fields(document)
                if "properties" in document:
                    paths.append({".".join(path) for path in fields if path})
                else:
                    paths.append(record_paths(document))
                terms.update(schema_terms)
                # Keep the earlier bounded term sample, including $defs, $ref
                # targets and branches, for other families and constraint
                # features. Only typed relationships (above) corroborate
                # scheduling, and scheduling rules skip structured sources.
                terms.update(fragments(document, strings=True))
                if source not in structured_signals:
                    signal = scheduling_schema_signal(fields, source, " | ".join(sorted(statement_terms)))
                    if signal:
                        structured_signals[source] = signal
            else:
                terms.update(fragments(document, strings=True))
        sources[source] = terms - statement_terms
        field_paths[source] = paths
    sources.update(instances=instance_keys, checker=checker_terms(checker))
    content = {source: " | ".join(sorted(terms)) for source, terms in sources.items()}

    evidence = []
    scores = {}
    # Storage limits and weighted objective values are common across families.
    # Before using generic weight and value clues, require a public item decision.
    knapsack_context = any(present(KNAPSACK_CONTEXT, content[source])
                           for source in ("statement", "output_schema")) or any(
        weighted_records(paths) for source in ("input_schema", "instances") for paths in field_paths[source])
    for family, rules in FAMILY_RULES.items():
        score = 0
        for source, sample in content.items():
            if family == "scheduling" and source in structured_sources:
                continue
            for signal, strength, terms in rules:
                if family == "knapsack" and signal in {"value under weight limit", "chosen items"} and not knapsack_context:
                    continue
                if signal == "submodular cardinality selection" and task.get("objective") == "minimize":
                    continue  # Marginal gains build a maximum, not a minimum.
                if all(present(term, sample) for term in terms):
                    weight = strength * SOURCE_WEIGHTS[source]
                    evidence.append({"family": family, "source": source, "signal": signal, "weight": weight})
                    score += weight
        if score:
            scores[family] = score

    # The checker's incidental names (such as expected_value or vehicle_type)
    # do not establish constraints on their own.
    feature_text = " | ".join(sample for source, sample in content.items() if source != "checker")
    features = sorted(detected_features(FEATURE_RULES, feature_text))
    # A schema can supply the tariff for explicit provisioning decisions in
    # the statement. Count the joint signal once without extra corroboration.
    provisioning_rules = FEATURE_RULES["resource_provisioning"][0]
    decision_rules = provisioning_rules[:3] + provisioning_rules[4:]
    if ("resource_provisioning" in features
            and all(present(rule, content["statement"]) for rule in decision_rules)
            and present(provisioning_rules[3], content["input_schema"])
            and not any(row["signal"] == "priced renewable resource provisioning" for row in evidence)):
        evidence.append({"family": "scheduling", "source": "statement",
                         "signal": "renewable resource decisions with an input tariff", "weight": 12})
        scores["scheduling"] = scores.get("scheduling", 0) + 12
    if "submodular_selection" in features and task.get("objective") == "minimize":
        features.remove("submodular_selection")
    if present(SHOPS, feature_text):
        # Stations of a shop hold machines. Its own models apply, not those of a line.
        features = [name for name in features if name not in LINE_FEATURES]
    elif {"ordered_stations", "fixed_station_count"}.issubset(features):
        if present(IRREGULAR_STATIONS, feature_text):
            features.append("irregular_station_times")
        elif {"fixed_cycle_time", "station_idle_objective"}.issubset(features) and "robust" in features:
            # A worst-case idle objective maximizes over stations, so "worst case" alone is no robust model.
            features.remove("robust")
        features.sort()
    for feature, family, signal, supports in dispatch_signals(content, field_paths):
        features.append(feature)
        for source in sorted(supports):
            weight = 8 * SOURCE_WEIGHTS[source]
            evidence.append({"family": family, "source": source, "signal": signal, "weight": weight})
            scores[family] = scores.get(family, 0) + weight
    matching = [strategy for strategy in SCHEDULING_STRATEGIES if set(strategy.requires).issubset(features)]
    if matching:
        for source, sample in content.items():
            if source == "checker" or source in structured_sources:
                continue
            signals = detected_features(SCHEDULING_DISCRIMINATORS, sample)
            matched_families = set()
            for strategy in matching:
                family = strategy.family
                if family not in matched_families and signals.intersection(strategy.requires):
                    weight = 5 * SOURCE_WEIGHTS[source]
                    evidence.append({"family": family, "source": source,
                                     "signal": f"{strategy.method} structure", "weight": weight})
                    scores[family] = scores.get(family, 0) + weight
                    matched_families.add(family)
    if (all(present(term, content["statement"]) for term in SHARED_FACILITY_RECOURSE)
            and all(present(term, content["output_schema"]) for term in SCENARIO_SHIPMENTS)):
        features = sorted(set(features) | {"two_stage", "continuous_recourse"})
    # A cardinality restriction alone does not make a binary quadratic program
    # a continuous convex subproblem. Require evidence for all three parts.
    if (present(patterns((r"continuous (?:variables?|weights?|quadratic|allocations?)|portfolio weights?",))[0], feature_text)
            and present(patterns((r"convex quadratic|positive semidefinite|covariance matrix|minimum variance",))[0], feature_text)
            and present(patterns((r"cardinality (?:bound|limit|constraint)|at most (?:[0-9]+|k) (?:nonzero |non zero )?(?:assets?|positions?|weights?|variables?|investments?)",))[0], feature_text)
            and not present(patterns((r"nonconvex|indefinite|concave|quadratic constraints?|binary (?:variables?|weights?|selection)|integer variables?",))[0], feature_text)):
        features = sorted(set(features) | {"cardinality_qp", "quadratic"})
    if (present(SAME_VEHICLE, feature_text)
            or ("pickup_delivery" in features and present(PAIRED_REQUESTS, feature_text))):
        features = sorted(set(features) | {"paired_pickup_delivery"})
    # The schema can corroborate a scheduling interpretation from the
    # statement, but does not establish objectives or specialist features.
    structural_support = any(row["family"] == "scheduling" and row["source"] == "statement"
                             for row in evidence)
    if structural_support:
        for source, (signal, paths) in structured_signals.items():
            weight = 3 * SOURCE_WEIGHTS[source]
            evidence.append({"family": "scheduling", "source": source, "signal": signal,
                             "weight": weight, "schema_fields": paths})
            scores["scheduling"] += weight
    schema_family_scores = {}
    if structural_support and structured_signals:
        for row in evidence:
            if row["source"] in {"input_schema", "output_schema"} and row["family"] not in GENERIC | {"scheduling"}:
                key = (row["source"], row["family"])
                schema_family_scores[key] = schema_family_scores.get(key, 0) + row["weight"]
    schema_conflicts = sorted({competing for (_, competing), weight in schema_family_scores.items()
                               if weight >= 3 * SOURCE_WEIGHTS["input_schema"]})
    # Commodity flows and shortest paths can be inputs to a location model.
    # Prefer an explicit site-selection witness when no decisions on arcs
    # are requested. Preserve the conflicting evidence and lower confidence.
    site_witness = any(e["source"] == "output_schema" and e["signal"] == "site selection"
                       for e in evidence)
    arc_witness = re.search(r"\b(?:arc flows?|flows? on|edge flows?|flow by|selected paths?|paths? used)\b",
                            content["output_schema"])
    # Submodularity describes the value of a set. Where the text also gives the structure of
    # another family, such as a schedule or a location model, that structure decides. One clue is not enough,
    # because it can be the setting of the choice or one kind of value.
    submodular = [row for row in evidence if row["signal"] == "submodular cardinality selection"]
    if submodular and any(score >= 16 and family not in GENERIC | {"knapsack"} for family, score in scores.items()):
        evidence = [row for row in evidence if row not in submodular]
        scores["knapsack"] -= sum(row["weight"] for row in submodular)
        if not scores["knapsack"]:
            del scores["knapsack"]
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
    if family == "routing":
        features.extend(name for name, rules in {
            "visit_groups": VISIT_GROUPS, "period_routing": PERIOD_ROUTING, **ROUTING_CONSTRAINTS,
        }.items() if any(present(term, feature_text) for term in rules))
        # Ready times denote the opening of service windows in point routing.
        # A separate release constraint needs an explicit model.
        if ("release_dates" in features and "time_windows" in features
                and present(DUE_TIME, feature_text) and not present(EXPLICIT_RELEASE, feature_text)):
            features.remove("release_dates")
        # A bare mention of uncertainty cannot establish the robust load model.
        if (present(ROUTING_UNCERTAIN, feature_text)
                and not {"budgeted_uncertainty", "demand_scenarios", "travel_uncertainty",
                         "unrecognized_uncertainty"}.intersection(features)):
            features.append("unrecognized_uncertainty")
        features.sort()
    # The extra scheduling terms overlap other domains. Keep them as evidence
    # for scheduling even when no specialist's required set is complete.
    if not matching and family != "scheduling":
        features = sorted(set(features) - SCHEDULING_FEATURES.keys())
    score = scores.get(family, 0)
    runner = next((other for other in contenders[1:]
                   if (family not in GENERIC or other not in GENERIC)
                   and not ("maritime_inventory_routing" in features and {family, other} == {"inventory", "routing"})
                   and other not in SUBSUMED.get(family, ())), None)
    runner_score = scores[runner] if runner else 0
    support = sorted({row["source"] for row in evidence if row["family"] == family})
    margin = score - runner_score
    failed = []
    if not contenders:
        failed.append("no_qualified_family")
    if margin < 5:
        failed.append("margin_below_5")
    if score < 1.25 * runner_score:
        failed.append("score_ratio_below_1_25")
    confidence = "low" if failed else "medium"
    if score < 17:
        failed.append("score_below_17")
    if len(support) < 2:
        failed.append("fewer_than_two_supporting_sources")
    if schema_conflicts:
        failed.append("conflicting_schema_families")
    if not failed:
        confidence = "high"
    return {
        **({"objective": task["objective"]} if task.get("objective") in ("minimize", "maximize") else {}),
        "family": family,
        "features": sorted(set(features)),
        "confidence": confidence,
        "confidence_explanation": {
            "score": score,
            "runner_up": {"family": runner, "score": runner_score} if runner else None,
            "margin": margin,
            "supporting_sources": support,
            "failed_conditions": failed,
            "schema_conflicts": schema_conflicts,
        },
        "alternatives": [{"family": other, "score": scores[other]} for other in ranked if other != family],
        "evidence": evidence,
        "scores": scores,
    }
