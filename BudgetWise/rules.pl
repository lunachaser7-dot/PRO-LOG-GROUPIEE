% ==============================================================================
% BudgetWise - Declarative Financial Advisor & Budget Rules (rules.pl)
% SWI-Prolog knowledge base consumed by three interchangeable runtimes:
%   1. pyswip embedded bridge   2. swipl CLI bridge   3. Python mirror
% Facts are asserted by server.py for the active ledger; advice predicates are
% pure logic over those facts, so the same rules drive every backend.
% ==============================================================================

% --- Dynamically asserted ledger facts (declared so empty ledgers never raise
%     existence errors when a fact table has no entries) ----------------------
:- dynamic income/1, expense/1.
:- dynamic category_spent/2, category_budget/2.
:- dynamic savings_goal/3, goal_deadline_months/2.
:- dynamic income_source/2.
:- dynamic essential_spent/1, discretionary_spent/1, fixed_bills/1.
:- dynamic monthly_surplus_capacity/1.

% ==============================================================================
% Core derived metrics
% ==============================================================================

savings_rate(Rate) :-
    income(Inc), Inc > 0,
    expense(Exp),
    Rate is ((Inc - Exp) / Inc) * 100.
savings_rate(0.0) :-
    income(Inc), Inc =< 0.

net_surplus(Net) :-
    income(I), expense(E),
    Net is I - E.

% 50 / 30 / 20 envelope: Needs (essential), Wants (discretionary), Savings.
envelope(NeedsPct, WantsPct, SavingsPct) :-
    income(I), I > 0,
    essential_spent(N),
    discretionary_spent(W),
    (net_surplus(S), S > 0 -> Savings = S ; Savings = 0.0),
    NeedsPct is N / I * 100,
    WantsPct is W / I * 100,
    SavingsPct is Savings / I * 100.

% Recurring / fixed obligations as a share of gross income.
fixed_bill_ratio(Ratio) :-
    income(I), I > 0,
    fixed_bills(F),
    Ratio is F / I * 100.

income_stream_count(Count) :-
    findall(Name, income_source(Name, _), Names),
    length(Names, Count).

% Largest expense category and its share of total spending.
dominant_category(Cat, SharePct) :-
    findall(Amt, category_spent(_, Amt), Amts),
    sum_list(Amts, Total), Total > 0,
    category_spent(Cat, Amt),
    SharePct is Amt / Total * 100,
    \+ (category_spent(C2, A2), A2 > Amt, C2 \= Cat).

% Emergency fund runway: funded emergency goal balance divided by monthly spend.
emergency_months(Months) :-
    expense(E), E > 0,
    savings_goal(Name, Current, _Target),
    sub_atom(Name, _, _, _, 'Emergency'),
    Months is Current / E.

% Required monthly deposit to hit a goal before its deadline.
goal_monthly_requirement(Name, Remaining, MonthsLeft, PerMonth) :-
    savings_goal(Name, Current, Target),
    Current < Target,
    goal_deadline_months(Name, MonthsLeft), MonthsLeft > 0,
    Remaining is Target - Current,
    PerMonth is Remaining / MonthsLeft.

% ==============================================================================
% Advice rules  --  advice(Level, Title, Message)
% Levels: critical | warning | success | info
% ==============================================================================

advice(critical, 'Deficit Alert', Msg) :-
    income(Inc), expense(Exp),
    Exp > Inc,
    Diff is Exp - Inc,
    format(atom(Msg), 'Expenses exceed income by ~2f. Freeze non-essential spending immediately.', [Diff]).

advice(warning, 'Low Savings Rate', Msg) :-
    income(Inc), Inc > 0,
    savings_rate(Rate), Rate >= 0, Rate < 20.0,
    format(atom(Msg), 'Savings rate is ~1f~c (below the 20~c 50/30/20 target). Automate transfers on payday.', [Rate, 37, 37]).

advice(success, 'Healthy Savings Rate', Msg) :-
    income(Inc), Inc > 0,
    savings_rate(Rate), Rate >= 20.0,
    format(atom(Msg), 'Strong savings rate of ~1f~c! You are beating the 20~c benchmark.', [Rate, 37, 37]).

advice(critical, 'No Income Recorded', Msg) :-
    income(Inc), Inc =< 0,
    expense(Exp), Exp > 0,
    format(atom(Msg), 'There are expenses (~2f) but no recorded income. Add income entries or review the month filter.', [Exp]).

advice(critical, 'Budget Exceeded', Msg) :-
    category_spent(Cat, Spent),
    category_budget(Cat, Limit), Limit > 0,
    Spent > Limit,
    Over is Spent - Limit,
    format(atom(Msg), 'Category "~w" exceeded its cap by ~2f (~2f / ~2f).', [Cat, Over, Spent, Limit]).

advice(warning, 'Approaching Cap', Msg) :-
    category_spent(Cat, Spent),
    category_budget(Cat, Limit), Limit > 0,
    Ratio is Spent / Limit,
    Ratio >= 0.80, Ratio =< 1.0,
    Pct is Ratio * 100,
    format(atom(Msg), 'Category "~w" has used ~1f~c of its monthly budget.', [Cat, Pct, 37]).

advice(warning, 'High Discretionary Spend', Msg) :-
    income(Inc), Inc > 0,
    (category_spent('Dining', D) -> true ; D = 0),
    (category_spent('Entertainment', E) -> true ; E = 0),
    Lifestyle is D + E,
    Pct is Lifestyle / Inc * 100,
    Pct > 30.0,
    format(atom(Msg), 'Dining & Entertainment represent ~1f~c of total income (recommended max: 30~c).', [Pct, 37, 37]).

advice(warning, 'Needs Above 50% Envelope', Msg) :-
    envelope(NeedsPct, _Wants, _Savings),
    NeedsPct > 50.0,
    format(atom(Msg), 'Essential needs are ~1f~c of income (50/30/20 target: <=50~c). Housing or utilities may be stretched.', [NeedsPct, 37, 37]).

advice(warning, 'Wants Above 30% Envelope', Msg) :-
    envelope(_Needs, WantsPct, _Savings),
    WantsPct > 30.0,
    format(atom(Msg), 'Discretionary wants are ~1f~c of income (50/30/20 target: <=30~c). Trim non-essential subscriptions.', [WantsPct, 37, 37]).

advice(success, 'Balanced 50/30/20 Envelope', Msg) :-
    envelope(NeedsPct, WantsPct, SavingsPct),
    NeedsPct =< 50.0, WantsPct =< 30.0, SavingsPct >= 20.0,
    format(atom(Msg), 'Balanced envelope: Needs ~1f~c, Wants ~1f~c, Savings ~1f~c. Keep this allocation.',
           [NeedsPct, 37, WantsPct, 37, SavingsPct, 37]).

advice(warning, 'High Fixed Bill Load', Msg) :-
    fixed_bill_ratio(Ratio), Ratio > 60.0,
    format(atom(Msg), 'Fixed/recurring bills consume ~1f~c of income. Above 60~c leaves little room for shocks.', [Ratio, 37, 37]).

advice(critical, 'Emergency Fund Too Thin', Msg) :-
    emergency_months(Months), Months < 3.0,
    format(atom(Msg), 'Emergency fund covers ~1f months of expenses (recommended >= 3). Prioritize this goal before discretionary spending.', [Months]).

advice(success, 'Emergency Fund Well Funded', Msg) :-
    emergency_months(Months), Months >= 6.0,
    format(atom(Msg), 'Emergency fund covers ~1f months of expenses (>= 6 target). Excellent safety cushion.', [Months]).

advice(critical, 'Goal Deadline Passed', Msg) :-
    savings_goal(Name, Current, Target), Current < Target,
    goal_deadline_months(Name, MonthsLeft), MonthsLeft =< 0,
    Remaining is Target - Current,
    format(atom(Msg), 'Goal "~w" is past its deadline with ~2f still outstanding. Revise the target or restart the plan.', [Name, Remaining]).

advice(warning, 'Aggressive Goal Pace Required', Msg) :-
    goal_monthly_requirement(Name, _Remaining, _MonthsLeft, PerMonth),
    monthly_surplus_capacity(Capacity),
    PerMonth > Capacity,
    format(atom(Msg), 'Goal "~w" needs ~2f/month but current surplus capacity is ~2f/month. Extend the deadline or increase deposits.',
           [Name, PerMonth, Capacity]).

advice(info, 'Goal On Track Pace', Msg) :-
    goal_monthly_requirement(Name, _Remaining, _MonthsLeft, PerMonth),
    monthly_surplus_capacity(Capacity),
    PerMonth =< Capacity, PerMonth > 0,
    format(atom(Msg), 'Goal "~w" needs ~2f/month and your ~2f/month surplus can cover it. Keep the autopay on.',
           [Name, PerMonth, Capacity]).

advice(info, 'Goal Milestone', Msg) :-
    savings_goal(Name, Current, Target), Target > 0, Current < Target,
    Pct is Current / Target * 100,
    Pct >= 75.0,
    Rem is Target - Current,
    format(atom(Msg), 'Savings goal "~w" is ~1f~c funded! Only ~2f remaining.', [Name, Pct, 37, Rem]).

advice(success, 'Goal Fully Funded', Msg) :-
    savings_goal(Name, Current, Target), Target > 0, Current >= Target,
    format(atom(Msg), 'Savings goal "~w" has been fully funded (~2f / ~2f). Well done!', [Name, Current, Target]).

advice(info, 'Multiple Income Streams', Msg) :-
    income_stream_count(Count), Count >= 2,
    format(atom(Msg), 'You have ~w active income streams. Diversified income strengthens budget resilience.', [Count]).

advice(info, 'Single Income Stream', Msg) :-
    income_stream_count(Count), Count =:= 1,
    format(atom(Msg), 'A single income source is feeding this budget. Consider a side income or a larger emergency buffer as protection.', []).

advice(warning, 'Category Spending Dominance', Msg) :-
    dominant_category(Cat, SharePct), SharePct > 40.0,
    format(atom(Msg), 'Category "~w" makes up ~1f~c of total expenses. Concentrated spend raises budget risk.', [Cat, SharePct, 37]).

% ==============================================================================
% Rule provenance: rule_source(Title, ClauseText) lets every backend attach the
% readable Prolog clause that fired, including the native pyswip/SWI-Prolog tier.
% ==============================================================================

rule_source('Deficit Alert',             "advice(critical,'Deficit Alert',Msg) :- income(Inc), expense(Exp), Exp > Inc, Diff is Exp-Inc.").
rule_source('Low Savings Rate',          "advice(warning,'Low Savings Rate',Msg) :- savings_rate(Rate), Rate >= 0, Rate < 20.0.").
rule_source('Healthy Savings Rate',      "advice(success,'Healthy Savings Rate',Msg) :- savings_rate(Rate), Rate >= 20.0.").
rule_source('No Income Recorded',       "advice(critical,'No Income Recorded',Msg) :- income(Inc), Inc =< 0, expense(Exp), Exp > 0.").
rule_source('Budget Exceeded',          "advice(critical,'Budget Exceeded',Msg) :- category_spent(Cat,Spent), category_budget(Cat,Limit), Spent > Limit.").
rule_source('Approaching Cap',          "advice(warning,'Approaching Cap',Msg) :- category_spent(Cat,Spent), category_budget(Cat,Limit), Spent/Limit >= 0.80.").
rule_source('High Discretionary Spend', "advice(warning,'High Discretionary Spend',Msg) :- (Dining+Entertainment)/Income*100 > 30.0.").
rule_source('Needs Above 50% Envelope',"advice(warning,'Needs Above 50% Envelope',Msg) :- envelope(N,_,_), N > 50.0.").
rule_source('Wants Above 30% Envelope',"advice(warning,'Wants Above 30% Envelope',Msg) :- envelope(_,W,_), W > 30.0.").
rule_source('Balanced 50/30/20 Envelope',"advice(success,'Balanced 50/30/20 Envelope',Msg) :- envelope(N,W,S), N=<50, W=<30, S>=20.").
rule_source('High Fixed Bill Load',     "advice(warning,'High Fixed Bill Load',Msg) :- fixed_bill_ratio(R), R > 60.0.").
rule_source('Emergency Fund Too Thin',  "advice(critical,'Emergency Fund Too Thin',Msg) :- emergency_months(M), M < 3.0.").
rule_source('Emergency Fund Well Funded',"advice(success,'Emergency Fund Well Funded',Msg) :- emergency_months(M), M >= 6.0.").
rule_source('Goal Deadline Passed',     "advice(critical,'Goal Deadline Passed',Msg) :- goal_deadline_months(Name,M), M =< 0, Current < Target.").
rule_source('Aggressive Goal Pace Required',"advice(warning,'Aggressive Goal Pace Required',Msg) :- goal_monthly_requirement(_,_,_,Per), Per > Capacity.").
rule_source('Goal On Track Pace',       "advice(info,'Goal On Track Pace',Msg) :- goal_monthly_requirement(_,_,_,Per), Per =< Capacity.").
rule_source('Goal Milestone',           "advice(info,'Goal Milestone',Msg) :- savings_goal(Name,Current,Target), Current/Target*100 >= 75.0.").
rule_source('Goal Fully Funded',       "advice(success,'Goal Fully Funded',Msg) :- savings_goal(Name,Current,Target), Current >= Target.").
rule_source('Multiple Income Streams', "advice(info,'Multiple Income Streams',Msg) :- income_stream_count(C), C >= 2.").
rule_source('Single Income Stream',    "advice(info,'Single Income Stream',Msg) :- income_stream_count(C), C =:= 1.").
rule_source('Category Spending Dominance',"advice(warning,'Category Spending Dominance',Msg) :- dominant_category(Cat,Share), Share > 40.0.").

% Top-level query used by server.py: enumerate every fired advice rule.
evaluate_all(Level, Title, Msg) :-
    advice(Level, Title, Msg).
