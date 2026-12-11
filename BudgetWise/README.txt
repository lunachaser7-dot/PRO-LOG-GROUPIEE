====================================================================
BudgetWise — Personal Finance & SWI-Prolog Logic Advisor (Enhanced)
====================================================================

BudgetWise pairs a Flask + vanilla-JS personal finance workspace with a
declarative SWI-Prolog knowledge base (rules.pl). Every ledger event is
asserted as Prolog facts; pure logic predicates derive advice, envelope
percentages, emergency-fund runway, and goal-feasibility plans.

--------------------------------------------------------------------
1. WHAT IS NEW IN THIS ENHANCED BUILD
--------------------------------------------------------------------
* Three-tier Prolog runtime with automatic fallback:
    1. pyswip        — embedded SWI-Prolog (libswipl), preferred
    2. swipl-cli     — spawned `swipl` process via prolog_driver.pl
    3. Python mirror — same rules in Python when no Prolog runtime exists
* Expanded rules.pl (21 advice clauses) with dynamic fact declarations so
  empty ledgers never raise existence errors:
    - 50/30/20 envelope analysis (Needs / Wants / Savings)
    - Emergency fund runway in months of spend
    - Goal deadline tracking and required monthly deposit feasibility
    - Fixed/recurring bill load vs income
    - Income-stream diversification and spending dominance
    - Fully-funded goal celebrations and overdue-deadline alerts
* Rule provenance: every insight carries the exact Prolog clause that fired.
* New API surface:
    GET /api/prolog/inspect  — engine backend, metrics, goal plan, rule count
    GET /api/prolog/query    — whitelisted live predicate bindings
* Rules Inspector UI: engine status cards, live metric grid, goal feasibility
  table, and a clickable predicate console.
* Automated bridge smoke tests under tests/smoke_test.py.

--------------------------------------------------------------------
2. INSTALLATION
--------------------------------------------------------------------
Python dependencies:
    pip install -r requirements.txt

Recommended: install the SWI-Prolog runtime for native logic evaluation:
    Ubuntu / Debian : sudo apt install swi-prolog-nox
    macOS           : brew install swi-prolog
    Windows         : install the stable release from
                      https://www.swi-prolog.org/download/stable
    Verify with:    swipl --version

If SWI-Prolog is absent, the app still runs on the Python mirror; the Rules
Inspector labels the active backend explicitly. Force a tier for testing:
    BW_PROLOG_BACKEND=pyswip|cli|mirror python server.py

--------------------------------------------------------------------
3. RUNNING THE APPLICATION
--------------------------------------------------------------------
Desktop App Mode (PyWebView):
    Windows:      run_budgetwise.bat
    Linux/macOS:  ./run_desktop.sh   (or python3 desktop.py)

Browser Mode (http://127.0.0.1:5050):
    Windows:      run_browser.bat
    Linux/macOS:  ./run_browser.sh   (or python3 server.py)

DEMO ACCOUNT
    Email:    demo@budgetwise.app
    Password: BudgetWise123!
    (Or click "Use Demo Credentials" on the Sign In screen.)

NEW USER ACCOUNTS
    New registrations receive the default category budget envelopes but start
    with an empty transaction ledger and no sample savings goals. This avoids
    mixing demonstration data with a real user's financial records.
    New accounts default to PHP (Philippine Peso); users can change currency
    from the application settings. The demo account retains sample data.

--------------------------------------------------------------------
4. TESTING THE PROLOG BRIDGE
--------------------------------------------------------------------
    python -m unittest tests.smoke_test -v
The suite exercises the pyswip, swipl-cli, and mirror tiers against a
synthetic ledger and checks advice titles, rule clauses, metrics, and the
whitelisted predicate queries. Set BW_PROLOG_BACKEND when running manually.

--------------------------------------------------------------------
5. HTTP API SUMMARY
--------------------------------------------------------------------
Auth:
    POST /api/auth/register | /api/auth/login | /api/auth/logout
    GET  /api/auth/me
Ledger:
    GET    /api/state[?month=YYYY-MM]     full workspace + advice + engine
    POST   /api/transactions
    PUT/DELETE /api/transactions/<id>
    POST   /api/transactions/apply-recurring
    POST   /api/budgets | DELETE /api/budgets/<category>
    POST   /api/goals | POST /api/goals/<id>/deposit | DELETE /api/goals/<id>
    POST   /api/settings/currency
    GET    /api/export/csv | POST /api/import/csv
Prolog engine:
    GET /api/prolog/inspect               backend, metrics, goal plan, rules
    GET /api/prolog/query?name=<predicate> whitelisted live bindings
        names: savings_rate, net_surplus, envelope, fixed_bill_ratio,
               emergency_months, income_streams, goal_requirement,
               dominant_category

--------------------------------------------------------------------
6. PROJECT LAYOUT
--------------------------------------------------------------------
    server.py            Flask API, three-tier Prolog bridge, SQLite layer
    rules.pl             declarative advice predicates and provenance facts
    prolog_driver.pl     CLI emitter used by the swipl subprocess backend
    desktop.py           PyWebView shell around the Flask server
    public/              index.html, app.js, style.css
    tests/smoke_test.py  bridge smoke tests (all tiers)
    build.py             PyInstaller standalone packaging

--------------------------------------------------------------------
7. PACKAGING A STANDALONE EXECUTABLE
--------------------------------------------------------------------
    python build.py        (or build_windows.bat on Windows)
Install SWI-Prolog on the build machine first; otherwise the packaged app
runs the mirror engine. rules.pl and prolog_driver.pl are bundled
automatically by build.py.

--------------------------------------------------------------------
8. TROUBLESHOOTING
--------------------------------------------------------------------
* Rules Inspector shows "Python mirror (no SWI runtime)":
    - `swipl --version` must work on PATH, or pyswip must load libswipl.
    - On Linux install swi-prolog-nox; on Windows add the SWI bin folder to PATH.
* An advice item reads "Rule Evaluator Note":
    - A clause raised a runtime type error; the driver skips it and keeps
      evaluating the remaining rules. Check rules.pl clause arguments.
* Database reset: stop the application, then delete data/budgetwise.db and
  restart; the demo account and sample ledger are re-seeded automatically.
* Native Prolog check: run `swipl --version` in Command Prompt. If the command
  is not found, install SWI-Prolog and add its `bin` directory to PATH.
* If the browser does not open automatically, start with run_browser.bat and
  open http://127.0.0.1:5050 in your browser.
