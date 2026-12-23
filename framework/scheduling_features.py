"""Structural vocabulary for the scheduling model contracts."""

ORDERED_STATIONS = (r"ordered (?:assembly )?(?:work ?)?stations?|assembly line (?:work ?)?stations?"
                    r"|(?:work ?)?stations? (?:are )?(?:arranged |placed |numbered )?"
                    r"(?:in (?:a )?(?:series|sequence|line(?: order)?)|in order(?! (?:to|that)\b))")
FIXED_STATION_COUNT = (r"(?:fixed|specified) (?:(?:work ?)?station count|number of (?:ordered )?"
                       r"(?:work ?)?stations)")
FIXED_CYCLE_TIME = (r"(?:fixed|common|given|specified) (?:line )?cycle times?"
                    r"|cycle time (?:[a-z] )?is (?:fixed|common|given|specified)")
WORST_CASE_STATION_IDLE = r"worst case (?:(?:work ?)?station )?idle times?"

SCHEDULING_FEATURES = {
    "candidate_departures": ((r"candidate (?:bus )?(?:trips?|departures?)|select(?:ing)? departures? from (?:a )?(?:list|pool)",),),
    "line_headways": ((r"(?:line|target|squared) headways?|headway (?:targets?|deviations?)",),),
    "vehicle_rotation": ((r"vehicle (?:rotations?|blocks?)|bus (?:rotations?|blocks?)|pull out",),),
    "passenger_queue": ((r"passenger (?:queues?|waiting)|waiting passengers?|boarding (?:capacity|limits?)",),),
    "piecewise_arrivals": ((r"arrival rates? (?:by|per|across) period|piecewise (?:constant )?(?:demand|arrival rates?)",),),
    "fixed_service_count": ((r"fixed (?:number|count) of (?:train )?(?:departures?|services?|trains?)|fixed service count",),),
    "crew_pieces": ((r"(?:crew|duty|depot to depot|work) pieces?|two piece duties|driver changes? at (?:the )?(?:home )?depot",),),
    "existing_duties": ((r"original (?:crew )?duties|disrupted (?:crew )?duties|duty recovery",),),
    "crew_transfers": ((r"(?:crew |directed )?taxi (?:transfers?|connections?|returns?)|duty change costs?",),),
    "carousel_assignment": ((r"(?:assign|allocat)\w* (?:outbound )?(?:flights?|baggage) (?:to )?carousels?|carousel (?:assignments?|station counts?)",),),
    "baggage_storage": ((r"baggage storage|storage depletion|carousel (?:storage|conveyor) loads?",),),
    "peak_thresholds": ((r"peak (?:utilization |workload )?thresholds?|threshold indicators?",),),
    "lockage": ((r"lockage(?:s| groupings?)?|lock chamber",),),
    "berth_queues": ((r"berth (?:queues?|orders?)|quay (?:queues?|service)",),),
    "geometric_mooring": ((r"mooring (?:coordinates?|choices?)|wall moorings?|ship to ship moorings?",),),
    "shared_crane_track": ((r"(?:cranes? (?:on|shar\w*) (?:a |the )?)shared (?:crane )?(?:rail|track)|rail mounted cranes?",),),
    "crane_handover": ((r"(?:crane|container) (?:handovers?|transfers?)|(?:interior|transfer) slots?",),),
    "crane_trajectory": ((r"(?:crane|cranes) positions?(?: at every tick)?|(?:tick by tick|per tick) (?:crane )?positions?|crane separation",),),
    "berth_placement": ((r"vessels? (?:choose|select) (?:a )?berth|assign(?:ing)? vessels? to berths?|berth (?:choice|placements?)",),),
    "shift_crane_profiles": ((r"shift based crane profiles?|crane (?:usage )?profiles? (?:by|per) shift|crane counts? per shift",),),
    "pooled_cranes": ((r"shared crane (?:pool|capacity)|crane (?:pool|capacity) (?:shared |across berths)",),),
    "production_lots": ((r"production lots?|capacitated lot sizing|lot sequenc\w*|minimum lot sizes?",),),
    "setup_carryover": ((r"setup carryover|carry(?:ing)? over (?:the )?setup|opening setup states?|setup state across periods",),),
    "stock_balance": ((r"inventory balances?|stock balances?|inventory holding costs?",),),
    "appointment_order": ((r"appointment (?:ordering|sequences?|orders?|times?)|patient (?:to|by) position|patient position assignments?",),),
    "robust_witness_rows": ((r"(?:linear|sparse) (?:robust )?(?:certificate|witness) (?:rows?|columns?)",),
                            (r"robust counterpart", r"(?:sparse|linear) (?:rows?|formulation|constraints?)")),
    "capacity_expansion": ((r"(?:generation|transmission|grid|power|energy) (?:capacity )?(?:expansion|investment)|invest(?:ment)? in (?:generation|transmission|grid) capacity",),),
    "cyclic_power_dispatch": ((r"cyclic (?:hourly |power )?dispatch|representative (?:power )?periods? wrap|representative (?:days?|periods?)",
                               r"dispatch|power balance|generation"),),
    "physical_unit_size": ((r"clustered thermal (?:units?|resources?)|thermal unit sizes?|physical unit sizes?|clustered unit commitment",),),
    "investment_tree": ((r"scenario tree", r"investment nodes?|(?:investment|capacity) (?:builds?|decisions?)|inherited (?:builds?|capacity)"),),
    "node_dispatch": ((r"(?:node|scenario day) (?:specific )?dispatch|dispatch by (?:node|scenario day)",),
                      (r"representative days?", r"scenarios? (?:within|per) (?:days?|nodes?)")),
    "gas_network": ((r"directed gas (?:flows?|networks?)|gas (?:pipelines?|nodal balances?|network)|gas supply segments?",),),
    "gas_power_coupling": ((r"gas fired generators?|gas to power coupling|fuel withdrawals? (?:for|by) generators?|generator (?:gas use|heat rates?)",),),
    "dc_power_balance": ((r"dc (?:power )?(?:flow|transmission|network)|dc nodal power balances?|voltage angles?",),),
    "finite_fleet_inventory": ((r"per depot fleet (?:limits?|capacit(?:y|ies))|depot capacities (?:limit|cap)|finite fleet at (?:each|every) depot|limited depot fleet",),),
    "fixed_crew_paths": ((r"fixed crew paths?|(?:original |existing )?duties (?:are |remain )?unchanged",),),
    "fixed_carousels": ((r"fixed carousel assignments?|carousel assignments? (?:are |remain )?fixed",),),
    "fixed_berth_orders": ((r"fixed berth (?:queues?|orders?)|berth (?:queues?|orders?) (?:are )?(?:already )?fixed",),),
    "overtime_costs": ((r"overtime (?:costs?|charges?|penalties?)",),),
    "machine_speed_choices": ((r"choose (?:processing |machine )?speeds?|variable machine speed|speed scaling",),),
    "arbitrary_storage_losses": ((r"nonlinear storage losses|state dependent storage efficiencies",),),
    "preemption": ((r"(?<!non )preempt(?:ion|ive|ed)(?! (?:is )?forbidden)|interruptible operations?|split operations? (?:across|into) (?:time|fragments?)",),),
    "identical_job_machines": ((r"identical (?:parallel )?machines?|single machine|one machine",),),
    "hard_horizon": ((r"(?:hard|fixed) (?:completion )?horizon|(?:finish|complete) (?:all jobs )?by the horizon|bounded completion horizon",),),
    # Deadline wording blocks every model without a guarded mapping. It does not
    # satisfy the common hard horizon that the tardiness specialists require.
    "hard_deadline": ((r"(?:finish|complete) by (?:the |a )?(?:hard )?deadline|hard (?:completion )?deadlines?",),),
    "compact_sequences": ((r"back to back|no idle gaps?|no idle time|contiguous (?:machine )?(?:jobs?|sequences?)|compact sequences?",),),
    "voluntary_idle": ((r"idle gaps? (?:are )?(?:allowed|permitted)|machines? (?:may|can) idle",),),
    "late_job_weight": ((r"(?:total |sum of )?(?:weights? of late jobs|weights? of tardy jobs|weighted (?:number|count) of (?:late|tardy) jobs|weights? of omitted jobs)",),),
    "job_due_dates": ((r"job due dates?|jobs? (?:have|with) (?:hard )?due dates?|jobs? (?:must )?finish by (?:their |its )?due dates?",),),
    "batch_machines": ((r"parallel batch machines?|batch processing machines?|capacitated batch(?:es| machines?)",),),
    "simultaneous_batch": ((r"longest (?:batch )?(?:member|job) duration|maximum duration (?:in|of) (?:the |a )?batch|jobs? in (?:the |a )?batch (?:start|run|finish) together",),),
    "total_completion": ((r"sum of (?:all |the )?(?:job )?completion times?|total (?:job )?completion times?",),),
    "common_job_permutation": ((r"common (?:job )?permutation|same (?:job )?permutation|same job order (?:on|across) (?:all |every )?machines?|permutation flow shop",),),
    "shared_machine_order": ((r"(?:no wait )?flow shop|same machine order|machines? in (?:the )?same order",),),
    "no_wait": ((r"no wait|no intermediate waiting|immediate(?:ly)? (?:next|following) operation|without waiting between (?:machines?|operations?) is required",),
                (r"operations? (?:must )?(?:follow|start) immediately", r"preceding|previous|predecessor|finishes?")),
    "no_idle_machines": ((r"no idle machines?|no idle flags?|no idle on (?:each |some )?machines?",),),
    "resource_provision": ((r"(?:paid|purchased?) (?:resource )?capacity|provision(?:ing|ed)? (?:renewable )?resources?|resource availability costs?|resource provision(?:ing)?",),),
    "peak_demand_cost": ((r"(?:cost|charge|pay(?:ing)?) (?:for|per) (?:the )?peak (?:concurrent |resource )?(?:loads?|demand|use)|peak concurrent load costs?|peak resource costs?",),),
    "signed_start_lags": ((r"signed (?:start |time )?lags?|negative (?:start |time )?lags?|minimum and maximum (?:start |time )?lags?",),),
    "period_bins": ((r"capacitated bins? (?:in|by|per) (?:each |a )?period|bin period pairs?|bin packing by period",),),
    "ordered_stations": (
        (r"ordered (?:assembly )?(?:work ?)?stations?|(?:work ?)?stations? (?:in|by) line order"
         r"|assembly line (?:work ?)?stations?",),
        # Jobs of a flow shop also visit stations in order. The line models need a fixed station count anyway.
        (rf"assembly line|{ORDERED_STATIONS}", FIXED_STATION_COUNT),
    ),
    "fixed_station_count": ((FIXED_STATION_COUNT,),),
    "fixed_cycle_time": ((FIXED_CYCLE_TIME, FIXED_STATION_COUNT),),
    "station_idle_objective": (
        (r"(?:largest|max(?:imum)?|worst) (?:(?:work ?)?station )?idle time|smallest station load",),
        (WORST_CASE_STATION_IDLE, FIXED_CYCLE_TIME),
    ),
    "cyclic_station_setups": ((r"backward (?:changeovers?|setups?)|last to first (?:setup|changeover)|return setup",),),
    "cycle_time_objective": ((r"minimi[sz]e (?:the )?(?:line )?cycle time|cycle time minimization",),),
    "contiguous_order_windows": ((r"contiguous (?:order |work )?windows?|consecutive work periods?|order windows?",),),
    "work_intensity": ((r"(?:work|processing|order) intensit(?:y|ies)|intensity bounds?",),),
    "shared_staff_overtime": ((r"unlimited overtime", r"shared workforce|regular (?:staff |workforce )?capacity"),),
    "nonlinear_tardiness": ((r"quadratic tardiness|tardiness (?:squared|penalty grows quadratically)",),),
    "unbounded_overtime": ((r"(?:unlimited|unbounded) overtime",),),
    # An explicit allowance of a positive amount of waiting is a different constraint.
    "operation_waiting": ((r"waiting between (?:operations?|machines?) (?:is )?(?:allowed|permitted)|jobs? (?:may|can) wait between machines?",),),
    "aircrew_pairings": ((r"aircrew pairings?|(?:flight|crew|airline) pairings?",),),
    "crew_activities": ((r"fixed (?:crew |nonflight )?activities(?! (?:are )?absent)|preassigned (?:leave|reserve blocks?)|existing leave and reserve",),),
    "flight_time_limits": ((r"(?:monthly|rolling|carry in) flight (?:minutes?|time|hours?)|flight time limits?",),),
    "personal_work_rules": ((r"(?:nurse|person|employee) specific (?:shift |work |roster )?rules?|personal (?:shift |work |roster )?rules?|individual shift group bounds?",),),
    "roster_coverage_mode": ((r"(?:penali[sz]ed|exact|minimum) (?:staffing|shift skill coverage)|(?:exact|minimum) staffing levels?|coverage shortfall penalties?",),),
    "thermal_commitment": ((r"unit commitment|thermal commitment|commitment (?:of|for) thermal (?:units?|generators?)",),),
    "single_power_bus": ((r"single (?:power )?bus|single node (?:power|electricity) system|single zone (?:power|electricity) system",),),
    "thermal_dispatch": ((r"dispatch(?:ing)? (?:thermal |committed )?(?:units?|generators?)|generator (?:dispatch|ramp(?:ing)? limits?)|thermal (?:generation|dispatch)",),),
    "nameplate_reserve": ((r"nameplate (?:capacity for |capacity )?reserves?|reserves? (?:from|based on) online (?:nameplate )?capacity",),),
    "common_commitment": ((r"(?:shared|common|one) (?:unit |thermal )?commitment (?:sequence|schedule|across|for)|same on off sequence",),),
    "scenario_dispatch": ((r"scenario (?:specific |dependent )?dispatch|dispatch (?:separately |independently )?(?:by|per|for each) scenario",),),
    "demand_reserve_forecasts": ((r"(?:scenario|forecast) demands? and reserves?|demand and reserve (?:forecasts?|scenarios?)",),),
    "single_generator": ((r"(?:single|one) (?:thermal )?generator|single (?:thermal )?unit self scheduling",),),
    "price_scenario_tree": ((r"(?:electricity |power )?price scenario tree|scenario tree (?:of|for) (?:electricity |power )?prices?",),),
    "expected_profit": ((r"expected (?:generation |generator |thermal )?profits?|expected (?:net )?revenues? less (?:[a-z]+ )?costs?",),),
    "shared_facility_assignment": ((r"(?:shared|common) facility assignments?|assign(?:ment)? (?:jobs?|orders?) to (?:facilities|workshops) before",
                                    r"facilit(?:y|ies)|workshops?"),),
    "scenario_processing_times": ((r"scenario (?:specific |dependent )?(?:processing times?|durations?)|uncertain (?:processing times?|durations?)",),),
    "scenario_starts": ((r"scenario (?:specific |dependent )?(?:start times?|starts?|schedules?)|schedule (?:jobs? )?(?:separately )?(?:by|per|in each) scenario",),),
    "operating_rooms": ((r"operating rooms?|surgical (?:rooms?|suites?)|operating (?:theatres?|theaters?)",),),
    "surgeon_calendars": ((r"surgeon calendars?|surgeon availability|surgeon deployments?|surgeon eligibility",),),
    "incision_timing": ((r"incision (?:start )?times?|case start times? (?:with|including) (?:prep|preparation)|preparation and cleaning times?",),),
    "shared_room_openings": ((r"(?:shared|common) (?:suite and )?room openings?|(?:room openings?|openings? and assignments?) (?:are )?(?:shared|fixed|decided) (?:across|before)",
                              r"scenarios?|uncertain (?:surgery |surgical )?durations?"),),
    "cancel_surgery_recourse": ((r"(?:surgery|surgical|case) cancellations? (?:by|per|in each) scenario|cancellation recourse|scenario (?:specific )?(?:cancellations?|performed cases?)",),),
    "unequal_scenario_weights": ((r"unequal scenario (?:weights?|probabilities)|nonuniform scenario (?:weights?|probabilities)",),),
    "cyclic_berth_use": ((r"cyclic berth(?:s| occupancy)?|repeating (?:crane )?period|berth occupancy (?:wraps|across the period boundary)",),),
    "yard_reservations": ((r"(?:exclusive )?yard (?:blocks?|reservations?)|yard block assignments?",),),
    "continuous_quay": ((r"continuous quay(?:s| coordinates?)?|quay coordinates?|berth(?:ing)? positions? (?:along|on) (?:the |a )?quay",),),
    "linked_port_calls": ((r"linked (?:port |quay )?calls?|(?:multi port|multiple ports?) (?:calls?|routes?|berth allocation)|successive port visits?",),),
    "sailing_choices": ((r"sailing (?:options?|choices?|modes?)|select\w* travel durations? and fuel costs?",),),
    "shared_flight_slots": ((r"(?:shared|common) (?:planned )?(?:flight |airport )?slots?|shared planned departures?|common flight (?:plan|schedule)",),),
    "weather_capacity": ((r"weather (?:specific |dependent )?(?:airport )?capacit(?:y|ies)|weather (?:specific |dependent )?arrival and departure envelopes?",),),
    "actual_flight_delays": ((r"(?:scenario|weather) (?:specific |dependent )?(?:flight |actual )?delays?|actual (?:departure and arrival |flight )?delays?",),),
    "fixed_timed_trips": ((r"fixed(?: time| timed)? trips?|predetermined trip (?:start and end )?times?|timed trips with fixed (?:start|departure) times?",),),
    "same_home_depot": ((r"same (?:home )?depot|return(?:ing)? to (?:its |the )?home depot|closed at its depot",),),
    "energy_reserve_delivery": ((r"ramp deliverable reserves?|reserve (?:ramp|deployment) requirements?",),),
    "breakable_yard_load": ((r"share(?:d)? yard blocks? between vessels|vessels? may share yard blocks?",),),
    "fixed_case_times": ((r"fixed (?:case starts?|incision times?)|externally assigned (?:case starts?|case start times?|incision times?)",),),
    "unbounded_surgeons": ((r"(?:unbounded|unlimited) surgeon (?:availability|capacity)|no limit on surgeon (?:availability|capacity)",),),
    "fixed_yard_allocations": ((r"fixed yard (?:blocks?|assignments?|allocations?)|yard blocks? (?:which )?(?:are )?preassigned",),),
}


# These descriptors carry evidence for the guarded mappings. They do not add
# constraints independently of the broad descriptors above.
SCHEDULING_MAPPING_EVIDENCE = {
    "integer_completion_deadline": ((
        r"(?:all (?:jobs|activities|operations)|each (?:job|activity|operation)) must (?:finish|complete) by the "
        r"(?:horizon|deadline) in (?:integer|integral) (?:time )?(?:ticks|units)",
    ),),
    "zero_duration_sink": ((r"(?:the )?(?:source and )?sink (?:has|have) zero duration",),),
    "sink_deadline_scope": ((
        r"only (?:the )?(?:(?:zero|positive) duration )?sink must (?:finish|complete) by the deadline",
    ),),
    "integer_sink_deadline": ((
        r"only the zero duration sink must (?:finish|complete) by the deadline in integer time ticks",
    ),),
    "required_completion_sum": ((
        r"minimi[sz]e (?:the )?(?:sum of (?:all |the )?(?:job )?completion times?|total (?:job )?completion times?)",
        r"all (?:jobs|activities|operations) (?:are mandatory|must be scheduled)",
    ),),
    "optional_completion_jobs": ((r"(?:some )?(?:jobs|activities|operations) (?:are optional|may be omitted)",),),
    # Guards: qualifiers that the narrow mappings cannot represent.
    "deadline_exception": ((
        r"(?:finish|complet|run)\w* (?:after|beyond|past|later than) the (?:deadline|horizon)|late completion|"
        r"may (?:finish|complete|run) later|(?:deadline|horizon)[^|]* (?:except|unless)\b",
    ),),
    "qualified_completion_sum": ((
        r"completion times?[^|]*\b(?:weight\w*|priorit\w*|multipl\w*|plus|penalt\w*|tardiness|lateness|only|subset|except)\b|"
        r"\b(?:weight\w*|priorit\w*)\b[^|]*completion times?",
    ),),
    "nonlinear_overtime_tariff": ((
        r"(?:tariff|price)[^|]*\b(?:first|beyond|tier\w*|step\w*|doubl\w*|increas\w*|nonlinear|piecewise|progressive)\b|"
        r"mandatory (?:integer )?(?:extra|additional) capacity|(?:extra|additional) capacity (?:is |must be )?(?:mandatory|required)",
    ),),
    "bounded_integer_overtime": ((
        r"minimi[sz]e (?:the )?(?:total )?overtime costs?",
        r"optional integer (?:extra|additional) capacity (?:for each resource and period|per resource per period)",
        r"finite integer (?:limit|upper bound)",
        r"fixed integer (?:tariff|price) per (?:extra|additional) capacity unit",
    ),),
}
SCHEDULING_FEATURES.update(SCHEDULING_MAPPING_EVIDENCE)
