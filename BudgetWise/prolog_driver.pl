% ==============================================================================
% prolog_driver.pl - CLI bridge driver for the swipl backend.
% server.py generates a temporary facts file that consults rules.pl and this
% driver, then invokes one of the exported goals:
%   swipl -q -f facts.pl -g "emit_all, halt."
%   swipl -q -f facts.pl -g "q_run('savings_rate(Rate)'), halt."
% Records are printed tab-delimited so Python can parse them without JSON deps.
% ==============================================================================

% ---- Full evaluation: advice, provenance, metrics, goal plans ---------------

emit_all :-
    emit_advice,
    emit_sources,
    emit_metrics,
    emit_goals,
    flush_output.

emit_advice :-
    findall(Level-Title-Msg,
            catch(advice(Level, Title, Msg), _E, fail),
            Pairs),
    member(Level-Title-Msg, Pairs),
    format('ADVICE'), put(9),
    format('~w', [Level]), put(9),
    format('~w', [Title]), put(9),
    format('~a~n', [Msg]),
    fail.
emit_advice.

emit_sources :-
    rule_source(Title, Clause),
    format('SOURCE'), put(9),
    format('~w', [Title]), put(9),
    format('~s~n', [Clause]),
    fail.
emit_sources.

emit_metrics :-
    (savings_rate(R)        -> metric('savings_rate', R)        ; true),
    (net_surplus(N)         -> metric('net_surplus', N)         ; true),
    (envelope(N, W, S)      -> (metric('needs_pct', N),
                                metric('wants_pct', W),
                                metric('savings_pct', S))       ; true),
    (fixed_bill_ratio(R)    -> metric('fixed_bill_ratio', R)    ; true),
    (emergency_months(M)    -> metric('emergency_months', M)    ; true),
    (income_stream_count(C) -> metric('income_streams', C)      ; true).

metric(Key, Val) :-
    format('METRIC'), put(9),
    format('~w', [Key]), put(9),
    (float(Val) -> format('~6f', [Val]) ; format('~w', [Val])),
    nl.

emit_goals :-
    savings_goal(Name, Current, Target),
    Remaining is Target - Current,
    (goal_deadline_months(Name, MonthsLeft) -> true ; MonthsLeft = -1),
    (goal_monthly_requirement(Name, Remaining, MonthsLeft, PerMonth) -> true ; PerMonth = -1),
    (monthly_surplus_capacity(Capacity) -> true ; Capacity = 0.0),
    format('GOAL'), put(9),
    format('~w', [Name]), put(9),
    format('~6f', [Remaining]), put(9),
    format('~w', [MonthsLeft]), put(9),
    (PerMonth < 0.0 -> format('n/a') ; format('~6f', [PerMonth])), put(9),
    ( MonthsLeft =< 0 -> format('overdue')
      ; PerMonth < 0.0 -> format('unbounded')
      ; PerMonth =< Capacity -> format('feasible')
      ; format('stretched') ),
    nl,
    fail.
emit_goals.

% ---- Interactive predicate query used by the Rules Inspector UI --------------
% GoalText is a quoted Prolog term such as 'envelope(Needs, Wants, Savings)'.
% BIND lines carry one variable per solution; BINDEND separates solutions.

q_run(GoalText) :-
    read_term_from_atom(GoalText, Goal, [variable_names(Named)]),
    forall((catch(Goal, _E, fail),
            q_bind(Named),
            format('BINDEND~n')),
           true).

q_bind(Named) :-
    member(VarName = Var, Named),
    format('BIND'), put(9),
    format('~w', [VarName]), put(9),
    (float(Var) -> format('~6f', [Var]) ; format('~w', [Var])),
    nl,
    fail.
q_bind(_).
