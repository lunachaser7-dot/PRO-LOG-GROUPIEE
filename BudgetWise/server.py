import csv
import functools
import hashlib
import hmac
import io
import os
import re
import secrets
import shutil
import sqlite3
import subprocess
import tempfile
import sys
from datetime import datetime

from flask import Flask, jsonify, request, send_from_directory, Response
from flask_cors import CORS

# PyInstaller extracts bundled read-only assets to _MEIPASS. Keep user data
# outside that temporary folder so records survive app restarts and updates.
BASE_DIR = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
PUBLIC_DIR = os.path.join(BASE_DIR, "public")
if getattr(sys, "frozen", False):
    if os.name == "nt":
        DATA_DIR = os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "BudgetWise", "data")
    else:
        DATA_DIR = os.path.join(os.path.expanduser("~"), ".budgetwise", "data")
else:
    DATA_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
DB_PATH = os.environ.get("BUDGETWISE_DB", os.path.join(DATA_DIR, "budgetwise.db"))
RULES_PATH = os.path.join(BASE_DIR, "rules.pl")
DRIVER_PATH = os.path.join(BASE_DIR, "prolog_driver.pl")

os.makedirs(DATA_DIR, exist_ok=True)

app = Flask(__name__, static_folder=PUBLIC_DIR, static_url_path="")
CORS(app, supports_credentials=True)

# ==============================================================================
# SWI-Prolog bridge
# Tiers, in priority order:
#   1. pyswip      - embedded SWI-Prolog via ctypes (libswipl)
#   2. swipl-cli   - spawned `swipl` process consulting rules.pl + a facts file
#   3. mirror      - Python implementation of rules.pl semantics (no runtime)
# Set BW_PROLOG_BACKEND=pyswip|cli|mirror to force a tier during testing.
# ==============================================================================

PROLOG_BACKEND = "mirror"      # pyswip | swipl-cli | mirror
PROLOG_AVAILABLE = False
PROLOG_VERSION = ""
_prolog_engine = None
_swipl_bin = None

ESSENTIAL_CATEGORIES = {"Housing", "Food & Groceries", "Utilities", "Transport", "Healthcare"}
WANT_CATEGORIES = {"Dining", "Entertainment", "Shopping"}


def _swipl_version():
    try:
        out = subprocess.run([_swipl_bin, "--version"], capture_output=True, text=True, timeout=10)
        m = re.search(r"version\s+([0-9][0-9a-zA-Z.\-]*)", out.stdout)
        return m.group(1) if m else "SWI-Prolog"
    except Exception:
        return "SWI-Prolog"


def _detect_prolog():
    global PROLOG_BACKEND, PROLOG_AVAILABLE, PROLOG_VERSION, _prolog_engine, _swipl_bin
    forced = os.environ.get("BW_PROLOG_BACKEND", "").strip().lower()

    if forced in ("mirror", "python"):
        PROLOG_BACKEND, PROLOG_AVAILABLE, PROLOG_VERSION = "mirror", False, ""
        return

    if forced in ("pyswip",) or forced == "":
        try:
            from pyswip import Prolog
            engine = Prolog()
            engine.consult(RULES_PATH.replace("\\", "/"))
            version = ""
            try:
                sols = list(engine.query("current_prolog_flag(version_data, semver(Major, Minor, Patch, _))"))
                if sols:
                    s = sols[0]
                    version = f"{s['Major']}.{s['Minor']}.{s['Patch']}"
            except Exception:
                try:
                    for s in engine.query("current_prolog_flag(version, V)"):
                        version = str(s["V"])
                except Exception:
                    pass
            _prolog_engine = engine
            PROLOG_BACKEND, PROLOG_AVAILABLE = "pyswip", True
            PROLOG_VERSION = version or "SWI-Prolog (pyswip)"
            return
        except Exception:
            _prolog_engine = None

    if forced in ("cli", "swipl", "swipl-cli", "") or PROLOG_BACKEND != "swipl-cli":
        candidate = shutil.which("swipl")
        if candidate:
            _swipl_bin = candidate
            PROLOG_BACKEND, PROLOG_AVAILABLE = "swipl-cli", True
            PROLOG_VERSION = _swipl_version()
            return

    PROLOG_BACKEND, PROLOG_AVAILABLE, PROLOG_VERSION = "mirror", False, ""


_detect_prolog()


def _atom(text):
    """Quote a Python string as a safe single-quoted Prolog atom."""
    safe = str(text).replace("\\", "\\\\").replace("'", "\\'")
    return f"'{safe}'"


def _py_value(v):
    if isinstance(v, bytes):
        return v.decode("utf-8", "replace")
    if isinstance(v, (int, float)):
        return v
    return str(v)


# ------------------------------------------------------------------------------
# Ledger aggregation shared by every Prolog tier and the API responses
# ------------------------------------------------------------------------------

def collect_financials(cur, uid, month=""):
    if month:
        cur.execute(
            "SELECT * FROM transactions WHERE user_id = ? AND date LIKE ? ORDER BY date DESC, id DESC",
            (uid, f"{month}%"),
        )
    else:
        cur.execute("SELECT * FROM transactions WHERE user_id = ? ORDER BY date DESC, id DESC", (uid,))
    transactions = [dict(r) for r in cur.fetchall()]

    cur.execute("SELECT * FROM budgets WHERE user_id = ? ORDER BY category ASC", (uid,))
    budget_rows = [dict(r) for r in cur.fetchall()]
    budgets_map = {r["category"]: r["monthly_limit"] for r in budget_rows}

    cur.execute("SELECT * FROM goals WHERE user_id = ? ORDER BY id ASC", (uid,))
    goals = [dict(r) for r in cur.fetchall()]

    total_income = sum(t["amount"] for t in transactions if t["type"] == "income")
    total_expense = sum(t["amount"] for t in transactions if t["type"] == "expense")

    category_totals = {}
    essential = 0.0
    discretionary = 0.0
    fixed_bills = 0.0
    income_sources = []
    for t in transactions:
        if t["type"] == "expense":
            category_totals[t["category"]] = category_totals.get(t["category"], 0.0) + t["amount"]
            if t["category"] in ESSENTIAL_CATEGORIES:
                essential += t["amount"]
            if t["category"] in WANT_CATEGORIES:
                discretionary += t["amount"]
            if t.get("recurring", "none") in ("weekly", "monthly"):
                fixed_bills += t["amount"]
        else:
            income_sources.append({"name": t["description"] or t["category"], "amount": float(t["amount"])})

    capacity = max(total_income - total_expense, 0.0)
    today = datetime.now()
    for g in goals:
        months_left = None
        raw_deadline = g.get("deadline") or ""
        if raw_deadline:
            try:
                y, m, _d = raw_deadline.split("-")
                months_left = max((int(y) - today.year) * 12 + (int(m) - today.month), 0)
            except Exception:
                months_left = None
        g["months_left"] = months_left

    agg = {
        "total_income": float(total_income),
        "total_expense": float(total_expense),
        "category_totals": category_totals,
        "budgets": budgets_map,
        "goals": goals,
        "essential": essential,
        "discretionary": discretionary,
        "fixed_bills": fixed_bills,
        "income_sources": income_sources,
        "capacity": capacity,
        "transactions": transactions,
    }
    return agg, budget_rows


def _facts(agg):
    return {
        "income": agg["total_income"],
        "expense": agg["total_expense"],
        "category_spent": list(agg["category_totals"].items()),
        "category_budget": list(agg["budgets"].items()),
        "savings_goal": [(g["name"], float(g["current_amount"]), float(g["target_amount"])) for g in agg["goals"]],
        "goal_deadline_months": [(g["name"], g["months_left"]) for g in agg["goals"] if g.get("months_left") is not None],
        "income_source": [(s["name"], s["amount"]) for s in agg["income_sources"]],
        "essential_spent": agg["essential"],
        "discretionary_spent": agg["discretionary"],
        "fixed_bills": agg["fixed_bills"],
        "monthly_surplus_capacity": agg["capacity"],
    }


def fact_count(facts):
    return (
        2
        + len(facts["category_spent"])
        + len(facts["category_budget"])
        + len(facts["savings_goal"])
        + len(facts["goal_deadline_months"])
        + len(facts["income_source"])
        + 4
    )


# ------------------------------------------------------------------------------
# Tier 1: pyswip embedded SWI-Prolog
# ------------------------------------------------------------------------------

def _pyswip_assert(engine, facts):
    for pred in ("income(_)", "expense(_)", "category_spent(_, _)", "category_budget(_, _)",
                 "savings_goal(_, _, _)", "goal_deadline_months(_, _)", "income_source(_, _)",
                 "essential_spent(_)", "discretionary_spent(_)", "fixed_bills(_)",
                 "monthly_surplus_capacity(_)"):
        list(engine.query(f"retractall({pred})"))

    engine.assertz(f"income({facts['income']})")
    engine.assertz(f"expense({facts['expense']})")
    for cat, spent in facts["category_spent"]:
        engine.assertz(f"category_spent({_atom(cat)}, {float(spent)})")
    for cat, limit in facts["category_budget"]:
        engine.assertz(f"category_budget({_atom(cat)}, {float(limit)})")
    for name, cur, tgt in facts["savings_goal"]:
        engine.assertz(f"savings_goal({_atom(name)}, {cur}, {tgt})")
    for name, months in facts["goal_deadline_months"]:
        engine.assertz(f"goal_deadline_months({_atom(name)}, {int(months)})")
    for name, amount in facts["income_source"]:
        engine.assertz(f"income_source({_atom(name)}, {float(amount)})")
    engine.assertz(f"essential_spent({facts['essential_spent']})")
    engine.assertz(f"discretionary_spent({facts['discretionary_spent']})")
    engine.assertz(f"fixed_bills({facts['fixed_bills']})")
    engine.assertz(f"monthly_surplus_capacity({facts['monthly_surplus_capacity']})")


def _pyswip_advice(engine, facts):
    _pyswip_assert(engine, facts)
    sources = {}
    for s in engine.query("rule_source(Title, Clause)"):
        sources[str(s["Title"])] = str(s["Clause"])

    results = []
    for sol in engine.query("evaluate_all(Level, Title, Msg)"):
        title = str(sol["Title"])
        results.append({
            "level": str(sol["Level"]),
            "title": title,
            "message": str(sol["Msg"]),
            "rule": sources.get(title, ""),
            "engine": "SWI-Prolog native (pyswip)",
        })
    return results


def _pyswip_solve(engine, goal_text):
    bindings = []
    for sol in engine.query(goal_text):
        bindings.append({k: _py_value(v) for k, v in sol.items()})
    return bindings


# ------------------------------------------------------------------------------
# Tier 2: swipl CLI subprocess
# ------------------------------------------------------------------------------

def _facts_file_text(facts):
    lines = [
        f":- consult('{RULES_PATH.replace(chr(92), '/')}').",
        f":- consult('{DRIVER_PATH.replace(chr(92), '/')}').",
        f"income({facts['income']}).",
        f"expense({facts['expense']}).",
        f"essential_spent({facts['essential_spent']}).",
        f"discretionary_spent({facts['discretionary_spent']}).",
        f"fixed_bills({facts['fixed_bills']}).",
        f"monthly_surplus_capacity({facts['monthly_surplus_capacity']}).",
    ]
    for cat, spent in facts["category_spent"]:
        lines.append(f"category_spent({_atom(cat)}, {float(spent)}).")
    for cat, limit in facts["category_budget"]:
        lines.append(f"category_budget({_atom(cat)}, {float(limit)}).")
    for name, cur, tgt in facts["savings_goal"]:
        lines.append(f"savings_goal({_atom(name)}, {cur}, {tgt}).")
    for name, months in facts["goal_deadline_months"]:
        lines.append(f"goal_deadline_months({_atom(name)}, {int(months)}).")
    for name, amount in facts["income_source"]:
        lines.append(f"income_source({_atom(name)}, {float(amount)}).")
    return "\n".join(lines) + "\n"


def _parse_cli_output(stdout):
    advice, sources, metrics, goals, bindings = [], {}, {}, [], []
    current = None
    for raw in stdout.splitlines():
        parts = raw.split("\t")
        if not parts:
            continue
        tag = parts[0]
        if tag == "ADVICE" and len(parts) >= 4:
            advice.append({"level": parts[1], "title": parts[2], "message": "\t".join(parts[3:]),
                           "rule": "", "engine": "SWI-Prolog CLI (swipl)"})
        elif tag == "SOURCE" and len(parts) >= 3:
            sources[parts[1]] = "\t".join(parts[2:])
        elif tag == "METRIC" and len(parts) >= 3:
            try:
                metrics[parts[1]] = float(parts[2])
            except ValueError:
                metrics[parts[1]] = parts[2]
        elif tag == "GOAL" and len(parts) >= 6:
            goals.append({
                "name": parts[1],
                "remaining": float(parts[2]) if parts[2] not in ("n/a", "-") else None,
                "months_left": int(parts[3]) if parts[3].lstrip("-").isdigit() else None,
                "required_per_month": float(parts[4]) if parts[4] not in ("n/a", "-") else None,
                "status": parts[5],
            })
        elif tag == "BIND" and len(parts) >= 3:
            if current is None:
                current = {}
            try:
                current[parts[1]] = float(parts[2])
            except ValueError:
                current[parts[1]] = parts[2]
        elif tag == "BINDEND":
            if current is not None:
                bindings.append(current)
            current = None
    for item in advice:
        item["rule"] = sources.get(item["title"], "")
    return {"advice": advice, "sources": sources, "metrics": metrics, "goals": goals, "bindings": bindings}


def _cli_run(facts, mode="evaluate", query_goal=None):
    if not _swipl_bin:
        raise RuntimeError("swipl executable not available")
    fd, path = tempfile.mkstemp(suffix=".pl", dir=DATA_DIR)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(_facts_file_text(facts))
        if mode == "query":
            goal = f"q_run('{query_goal}'), halt."
        else:
            goal = "emit_all, halt."
        proc = subprocess.run(
            [_swipl_bin, "-q", "-f", path, "-g", goal],
            capture_output=True, text=True, timeout=25,
        )
        if proc.returncode != 0 and not proc.stdout.strip():
            raise RuntimeError(f"swipl failed: {proc.stderr.strip()[:300]}")
        return _parse_cli_output(proc.stdout)
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass


# ------------------------------------------------------------------------------
# Tier 3: Python mirror of rules.pl semantics (used when no Prolog runtime)
# ------------------------------------------------------------------------------

def _mirror_metrics(agg):
    inc, exp = agg["total_income"], agg["total_expense"]
    savings_rate = ((inc - exp) / inc * 100.0) if inc > 0 else 0.0
    needs_pct = (agg["essential"] / inc * 100.0) if inc > 0 else 0.0
    wants_pct = (agg["discretionary"] / inc * 100.0) if inc > 0 else 0.0
    savings_pct = (max(inc - exp, 0.0) / inc * 100.0) if inc > 0 else 0.0
    fixed_ratio = (agg["fixed_bills"] / inc * 100.0) if inc > 0 else 0.0

    emergency_months = None
    for g in agg["goals"]:
        if "emergency" in g["name"].lower() and exp > 0:
            emergency_months = float(g["current_amount"]) / exp
            break

    goals_out = []
    for g in agg["goals"]:
        remaining = float(g["target_amount"]) - float(g["current_amount"])
        months = g.get("months_left")
        per_month = None
        status = "funded" if remaining <= 0 else "unbounded"
        if remaining > 0:
            if months is None:
                status = "unbounded"
            elif months <= 0:
                status = "overdue"
            else:
                per_month = remaining / months
                status = "feasible" if per_month <= agg["capacity"] else "stretched"
        goals_out.append({
            "name": g["name"],
            "remaining": max(remaining, 0.0),
            "months_left": months,
            "required_per_month": per_month,
            "status": status,
        })

    return {
        "savings_rate": savings_rate,
        "net_surplus": inc - exp,
        "needs_pct": needs_pct,
        "wants_pct": wants_pct,
        "savings_pct": savings_pct,
        "fixed_bill_ratio": fixed_ratio,
        "emergency_months": emergency_months,
        "income_streams": len(agg["income_sources"]),
        "goals": goals_out,
    }


def _mirror_advice(agg):
    res = []
    inc, exp = agg["total_income"], agg["total_expense"]
    cats, budgets = agg["category_totals"], agg["budgets"]
    mirror_engine = "Python mirror (rules.pl semantics)"

    if exp > inc:
        diff = exp - inc
        res.append({"level": "critical", "title": "Deficit Alert",
                    "message": f"Expenses exceed income by {diff:,.2f}. Freeze non-essential spending immediately.",
                    "rule": "advice(critical,'Deficit Alert',Msg) :- income(Inc), expense(Exp), Exp > Inc.",
                    "engine": mirror_engine})

    if inc > 0:
        rate = ((inc - exp) / inc) * 100.0
        if 0 <= rate < 20.0:
            res.append({"level": "warning", "title": "Low Savings Rate",
                        "message": f"Savings rate is {rate:.1f}% (below the 20% 50/30/20 target). Automate transfers on payday.",
                        "rule": "advice(warning,'Low Savings Rate',Msg) :- savings_rate(Rate), Rate >= 0, Rate < 20.0.",
                        "engine": mirror_engine})
        elif rate >= 20.0:
            res.append({"level": "success", "title": "Healthy Savings Rate",
                        "message": f"Strong savings rate of {rate:.1f}%! You are beating the 20% benchmark.",
                        "rule": "advice(success,'Healthy Savings Rate',Msg) :- savings_rate(Rate), Rate >= 20.0.",
                        "engine": mirror_engine})

    if inc <= 0 and exp > 0:
        res.append({"level": "critical", "title": "No Income Recorded",
                    "message": f"There are expenses ({exp:,.2f}) but no recorded income. Add income entries or review the month filter.",
                    "rule": "advice(critical,'No Income Recorded',Msg) :- income(Inc), Inc =< 0, expense(Exp), Exp > 0.",
                    "engine": mirror_engine})

    for cat, limit in budgets.items():
        spent = cats.get(cat, 0.0)
        if limit > 0:
            if spent > limit:
                res.append({"level": "critical", "title": "Budget Exceeded",
                            "message": f'Category "{cat}" exceeded its cap by {spent - limit:,.2f} ({spent:,.2f} / {limit:,.2f}).',
                            "rule": "advice(critical,'Budget Exceeded',Msg) :- category_spent(Cat,Spent), category_budget(Cat,Limit), Spent > Limit.",
                            "engine": mirror_engine})
            elif spent / limit >= 0.80:
                pct = spent / limit * 100.0
                res.append({"level": "warning", "title": "Approaching Cap",
                            "message": f'Category "{cat}" has used {pct:.1f}% of its monthly budget.',
                            "rule": "advice(warning,'Approaching Cap',Msg) :- Spent/Limit >= 0.80.",
                            "engine": mirror_engine})

    lifestyle = cats.get("Dining", 0.0) + cats.get("Entertainment", 0.0)
    if inc > 0 and lifestyle / inc * 100.0 > 30.0:
        pct = lifestyle / inc * 100.0
        res.append({"level": "warning", "title": "High Discretionary Spend",
                    "message": f"Dining & Entertainment represent {pct:.1f}% of total income (recommended max: 30%).",
                    "rule": "advice(warning,'High Discretionary Spend',Msg) :- (D+E)/Inc*100 > 30.0.",
                    "engine": mirror_engine})

    if inc > 0:
        needs = agg["essential"] / inc * 100.0
        wants = agg["discretionary"] / inc * 100.0
        savings = max(inc - exp, 0.0) / inc * 100.0
        if needs > 50.0:
            res.append({"level": "warning", "title": "Needs Above 50% Envelope",
                        "message": f"Essential needs are {needs:.1f}% of income (50/30/20 target: <=50%). Housing or utilities may be stretched.",
                        "rule": "advice(warning,'Needs Above 50% Envelope',Msg) :- envelope(N,_,_), N > 50.0.",
                        "engine": mirror_engine})
        if wants > 30.0:
            res.append({"level": "warning", "title": "Wants Above 30% Envelope",
                        "message": f"Discretionary wants are {wants:.1f}% of income (50/30/20 target: <=30%). Trim non-essential subscriptions.",
                        "rule": "advice(warning,'Wants Above 30% Envelope',Msg) :- envelope(_,W,_), W > 30.0.",
                        "engine": mirror_engine})
        if needs <= 50.0 and wants <= 30.0 and savings >= 20.0:
            res.append({"level": "success", "title": "Balanced 50/30/20 Envelope",
                        "message": f"Balanced envelope: Needs {needs:.1f}%, Wants {wants:.1f}%, Savings {savings:.1f}%. Keep this allocation.",
                        "rule": "advice(success,'Balanced 50/30/20 Envelope',Msg) :- N=<50, W=<30, S>=20.",
                        "engine": mirror_engine})

    if inc > 0 and agg["fixed_bills"] / inc * 100.0 > 60.0:
        ratio = agg["fixed_bills"] / inc * 100.0
        res.append({"level": "warning", "title": "High Fixed Bill Load",
                    "message": f"Fixed/recurring bills consume {ratio:.1f}% of income. Above 60% leaves little room for shocks.",
                    "rule": "advice(warning,'High Fixed Bill Load',Msg) :- fixed_bill_ratio(R), R > 60.0.",
                    "engine": mirror_engine})

    metrics = _mirror_metrics(agg)
    if metrics["emergency_months"] is not None:
        months = metrics["emergency_months"]
        if months < 3.0:
            res.append({"level": "critical", "title": "Emergency Fund Too Thin",
                        "message": f"Emergency fund covers {months:.1f} months of expenses (recommended >= 3). Prioritize this goal before discretionary spending.",
                        "rule": "advice(critical,'Emergency Fund Too Thin',Msg) :- emergency_months(M), M < 3.0.",
                        "engine": mirror_engine})
        elif months >= 6.0:
            res.append({"level": "success", "title": "Emergency Fund Well Funded",
                        "message": f"Emergency fund covers {months:.1f} months of expenses (>= 6 target). Excellent safety cushion.",
                        "rule": "advice(success,'Emergency Fund Well Funded',Msg) :- emergency_months(M), M >= 6.0.",
                        "engine": mirror_engine})

    for g in agg["goals"]:
        current, target = float(g["current_amount"]), float(g["target_amount"])
        remaining = target - current
        months = g.get("months_left")
        if remaining > 0 and months is not None and months <= 0:
            res.append({"level": "critical", "title": "Goal Deadline Passed",
                        "message": f'Goal "{g["name"]}" is past its deadline with {remaining:,.2f} still outstanding. Revise the target or restart the plan.',
                        "rule": "advice(critical,'Goal Deadline Passed',Msg) :- months_left =< 0, Current < Target.",
                        "engine": mirror_engine})
        elif remaining > 0 and months:
            per = remaining / months
            if per > agg["capacity"]:
                res.append({"level": "warning", "title": "Aggressive Goal Pace Required",
                            "message": f'Goal "{g["name"]}" needs {per:,.2f}/month but current surplus capacity is {agg["capacity"]:,.2f}/month. Extend the deadline or increase deposits.',
                            "rule": "advice(warning,'Aggressive Goal Pace Required',Msg) :- PerMonth > Capacity.",
                            "engine": mirror_engine})
            elif per > 0:
                res.append({"level": "info", "title": "Goal On Track Pace",
                            "message": f'Goal "{g["name"]}" needs {per:,.2f}/month and your {agg["capacity"]:,.2f}/month surplus can cover it. Keep the autopay on.',
                            "rule": "advice(info,'Goal On Track Pace',Msg) :- PerMonth =< Capacity.",
                            "engine": mirror_engine})
        if target > 0 and 0 <= current < target:
            pct = current / target * 100.0
            if pct >= 75.0:
                res.append({"level": "info", "title": "Goal Milestone",
                            "message": f'Savings goal "{g["name"]}" is {pct:.1f}% funded! Only {remaining:,.2f} remaining.',
                            "rule": "advice(info,'Goal Milestone',Msg) :- Current/Target*100 >= 75.0.",
                            "engine": mirror_engine})
        if target > 0 and current >= target:
            res.append({"level": "success", "title": "Goal Fully Funded",
                        "message": f'Savings goal "{g["name"]}" has been fully funded ({current:,.2f} / {target:,.2f}). Well done!',
                        "rule": "advice(success,'Goal Fully Funded',Msg) :- Current >= Target.",
                        "engine": mirror_engine})

    streams = len(agg["income_sources"])
    if streams >= 2:
        res.append({"level": "info", "title": "Multiple Income Streams",
                    "message": f"You have {streams} active income streams. Diversified income strengthens budget resilience.",
                    "rule": "advice(info,'Multiple Income Streams',Msg) :- income_stream_count(C), C >= 2.",
                    "engine": mirror_engine})
    elif streams == 1:
        res.append({"level": "info", "title": "Single Income Stream",
                    "message": "A single income source is feeding this budget. Consider a side income or a larger emergency buffer as protection.",
                    "rule": "advice(info,'Single Income Stream',Msg) :- income_stream_count(C), C =:= 1.",
                    "engine": mirror_engine})

    total_spent = sum(cats.values())
    if total_spent > 0:
        top_cat, top_amt = max(cats.items(), key=lambda kv: kv[1])
        share = top_amt / total_spent * 100.0
        if share > 40.0:
            res.append({"level": "warning", "title": "Category Spending Dominance",
                        "message": f'Category "{top_cat}" makes up {share:.1f}% of total expenses. Concentrated spend raises budget risk.',
                        "rule": "advice(warning,'Category Spending Dominance',Msg) :- dominant_category(Cat,Share), Share > 40.0.",
                        "engine": mirror_engine})

    return res


# ------------------------------------------------------------------------------
# Unified evaluation entry point with automatic tier fallback
# ------------------------------------------------------------------------------

def evaluate_advice(agg):
    facts = _facts(agg)
    errors = []

    if PROLOG_BACKEND == "pyswip" and _prolog_engine is not None:
        try:
            return _pyswip_advice(_prolog_engine, facts), "pyswip"
        except Exception as exc:
            errors.append(f"pyswip: {exc}")

    if _swipl_bin:
        try:
            out = _cli_run(facts, mode="evaluate")
            if out["advice"]:
                return out["advice"], "swipl-cli"
        except Exception as exc:
            errors.append(f"swipl-cli: {exc}")

    advice = _mirror_advice(agg)
    if errors:
        for item in advice:
            item["fallback_note"] = "; ".join(errors)
    return advice, "mirror"


def run_metrics(agg):
    """Scalar engine metrics for the inspector UI; tier-fallback aware."""
    facts = _facts(agg)
    if PROLOG_BACKEND == "pyswip" and _prolog_engine is not None:
        try:
            _pyswip_assert(_prolog_engine, facts)
            m = {}
            for key, goal in [
                ("savings_rate", "savings_rate(R)"),
                ("net_surplus", "net_surplus(N)"),
                ("fixed_bill_ratio", "fixed_bill_ratio(R)"),
                ("emergency_months", "emergency_months(M)"),
                ("income_streams", "income_stream_count(C)"),
            ]:
                sols = _pyswip_solve(_prolog_engine, goal)
                if sols:
                    var = list(sols[0].keys())[0]
                    m[key] = sols[0][var]
            env = _pyswip_solve(_prolog_engine, "envelope(N, W, S)")
            if env:
                m["needs_pct"], m["wants_pct"], m["savings_pct"] = env[0]["N"], env[0]["W"], env[0]["S"]
            goals_out = []
            for g in agg["goals"]:
                goals_out.append({
                    "name": g["name"],
                    "remaining": max(float(g["target_amount"]) - float(g["current_amount"]), 0.0),
                    "months_left": g.get("months_left"),
                    "required_per_month": None,
                    "status": "unbounded",
                })
            reqs = _pyswip_solve(_prolog_engine, "goal_monthly_requirement(Name, Remaining, MonthsLeft, PerMonth)")
            capacity = agg["capacity"]
            for row in reqs:
                for g in goals_out:
                    if g["name"] == str(row["Name"]):
                        g["required_per_month"] = row["PerMonth"]
                        g["status"] = "feasible" if row["PerMonth"] <= capacity else "stretched"
            m["goals"] = goals_out
            m["_backend"] = "pyswip"
            return m
        except Exception:
            pass

    if _swipl_bin:
        try:
            out = _cli_run(facts, mode="evaluate")
            m = out["metrics"]
            m["goals"] = out["goals"]
            m["_backend"] = "swipl-cli"
            return m
        except Exception:
            pass

    m = _mirror_metrics(agg)
    m["_backend"] = "mirror"
    return m


# Whitelisted interactive predicates exposed by /api/prolog/query
QUERY_DEFS = {
    "savings_rate": {"label": "savings_rate(Rate)", "goal": "savings_rate(Rate)",
                     "description": "Savings percentage of gross income"},
    "net_surplus": {"label": "net_surplus(Net)", "goal": "net_surplus(Net)",
                    "description": "Income minus total expenses"},
    "envelope": {"label": "envelope(Needs, Wants, Savings)", "goal": "envelope(Needs, Wants, Savings)",
                 "description": "50/30/20 envelope percentages"},
    "fixed_bill_ratio": {"label": "fixed_bill_ratio(Ratio)", "goal": "fixed_bill_ratio(Ratio)",
                         "description": "Recurring bills as % of income"},
    "emergency_months": {"label": "emergency_months(Months)", "goal": "emergency_months(Months)",
                         "description": "Emergency fund runway in months of spend"},
    "income_streams": {"label": "income_stream_count(Count)", "goal": "income_stream_count(Count)",
                       "description": "Number of recorded income entries"},
    "goal_requirement": {"label": "goal_monthly_requirement(Name, Remaining, MonthsLeft, PerMonth)",
                         "goal": "goal_monthly_requirement(Name, Remaining, MonthsLeft, PerMonth)",
                         "description": "Required monthly deposit per goal"},
    "dominant_category": {"label": "dominant_category(Cat, SharePct)",
                          "goal": "dominant_category(Cat, SharePct)",
                          "description": "Largest expense category and share"},
}


def run_query(name, agg):
    definition = QUERY_DEFS.get(name)
    if not definition:
        return None
    facts = _facts(agg)
    goal = definition["goal"]

    if PROLOG_BACKEND == "pyswip" and _prolog_engine is not None:
        try:
            _pyswip_assert(_prolog_engine, facts)
            return {"label": definition["label"], "description": definition["description"],
                    "backend": "pyswip", "bindings": _pyswip_solve(_prolog_engine, goal)}
        except Exception:
            pass

    if _swipl_bin:
        try:
            out = _cli_run(facts, mode="query", query_goal=goal)
            return {"label": definition["label"], "description": definition["description"],
                    "backend": "swipl-cli", "bindings": out["bindings"]}
        except Exception:
            pass

    # Mirror bindings
    m = _mirror_metrics(agg)
    table = {
        "savings_rate": [{"Rate": m["savings_rate"]}],
        "net_surplus": [{"Net": m["net_surplus"]}],
        "envelope": [{"Needs": m["needs_pct"], "Wants": m["wants_pct"], "Savings": m["savings_pct"]}],
        "fixed_bill_ratio": [{"Ratio": m["fixed_bill_ratio"]}],
        "emergency_months": [{"Months": m["emergency_months"]}] if m["emergency_months"] is not None else [],
        "income_streams": [{"Count": m["income_streams"]}],
        "goal_requirement": [{"Name": g["name"], "Remaining": g["remaining"],
                               "MonthsLeft": g["months_left"], "PerMonth": g["required_per_month"]}
                              for g in m["goals"] if g["required_per_month"] is not None],
        "dominant_category": [],
    }
    if name == "dominant_category" and agg["category_totals"]:
        top_cat, top_amt = max(agg["category_totals"].items(), key=lambda kv: kv[1])
        total = sum(agg["category_totals"].values())
        table["dominant_category"] = [{"Cat": top_cat, "SharePct": top_amt / total * 100.0}]
    return {"label": definition["label"], "description": definition["description"],
            "backend": "mirror", "bindings": table.get(name, [])}


def engine_info(facts_count=0):
    return {
        "backend": PROLOG_BACKEND,
        "available": PROLOG_AVAILABLE,
        "version": PROLOG_VERSION,
        "swipl_path": _swipl_bin,
        "facts_count": facts_count,
    }


# ==============================================================================
# Database layer (unchanged schema)
# ==============================================================================

def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def hash_password(password: str, salt: str = None) -> str:
    if not salt:
        salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 120000).hex()
    return f"{salt}${digest}"


def verify_password(password: str, stored_hash: str) -> bool:
    if "$" not in stored_hash:
        return False
    salt, expected_hex = stored_hash.split("$", 1)
    actual_hex = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 120000).hex()
    return hmac.compare_digest(actual_hex, expected_hex)


def seed_user_data(cur, user_id: int, include_demo_data: bool = False):
    default_budgets = [
        ("Housing", 1500.0),
        ("Food & Groceries", 500.0),
        ("Dining", 250.0),
        ("Transport", 200.0),
        ("Utilities", 180.0),
        ("Entertainment", 150.0),
        ("Healthcare", 150.0),
        ("Shopping", 200.0),
        ("Education", 150.0),
    ]
    cur.executemany(
        "INSERT INTO budgets (user_id, category, monthly_limit) VALUES (?, ?, ?)",
        [(user_id, cat, lim) for cat, lim in default_budgets],
    )

    # Real registrations start with a clean ledger. Only the built-in demo
    # account receives illustrative transactions and savings goals.
    if not include_demo_data:
        cur.execute(
            "INSERT OR IGNORE INTO settings (user_id, key, value) VALUES (?, 'currency', 'PHP')",
            (user_id,),
        )
        return

    today = datetime.now().strftime("%Y-%m")
    sample_tx = [
        (f"{today}-01", "Monthly Salary Deposit", "Salary", "income", 4500.00, "monthly", "Primary paycheck"),
        (f"{today}-02", "Freelance Web Project", "Freelance", "income", 850.00, "none", "Client milestone"),
        (f"{today}-03", "Apartment Rent", "Housing", "expense", 1450.00, "monthly", "Auto-debit"),
        (f"{today}-05", "Supermarket Weekly Run", "Food & Groceries", "expense", 165.40, "weekly", ""),
        (f"{today}-07", "Electric & Fiber Internet", "Utilities", "expense", 142.00, "monthly", ""),
        (f"{today}-10", "Bistro Dinner with Friends", "Dining", "expense", 84.50, "none", ""),
        (f"{today}-12", "Fuel & Transit Pass", "Transport", "expense", 95.00, "monthly", ""),
        (f"{today}-15", "Streaming & Cloud Subscriptions", "Entertainment", "expense", 48.99, "monthly", ""),
        (f"{today}-18", "Pharmacy & Checkup", "Healthcare", "expense", 60.00, "none", ""),
    ]
    cur.executemany(
        "INSERT INTO transactions (user_id, date, description, category, type, amount, recurring, notes) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        [(user_id, *row) for row in sample_tx],
    )

    sample_goals = [
        ("Emergency Fund (6 Months)", 8200.00, 10000.00, "2027-06-01"),
        ("New Workstation Laptop", 1150.00, 1800.00, "2027-03-01"),
        ("Travel & Vacation Reserve", 900.00, 2500.00, "2027-09-01"),
    ]
    cur.executemany(
        "INSERT INTO goals (user_id, name, current_amount, target_amount, deadline) VALUES (?, ?, ?, ?, ?)",
        [(user_id, *g) for g in sample_goals],
    )

    cur.execute(
        "INSERT OR IGNORE INTO settings (user_id, key, value) VALUES (?, 'currency', 'PHP')",
        (user_id,),
    )


def init_db():
    conn = get_db()
    cur = conn.cursor()
    cur.executescript("""
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            full_name TEXT NOT NULL,
            email TEXT NOT NULL UNIQUE,
            password_hash TEXT NOT NULL,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS sessions (
            token TEXT PRIMARY KEY,
            user_id INTEGER NOT NULL,
            created_at TEXT NOT NULL,
            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS transactions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL DEFAULT 1,
            date TEXT NOT NULL,
            description TEXT NOT NULL,
            category TEXT NOT NULL,
            type TEXT NOT NULL CHECK(type IN ('income', 'expense')),
            amount REAL NOT NULL,
            recurring TEXT DEFAULT 'none',
            notes TEXT DEFAULT ''
        );

        CREATE TABLE IF NOT EXISTS budgets (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL DEFAULT 1,
            category TEXT NOT NULL,
            monthly_limit REAL NOT NULL,
            UNIQUE(user_id, category)
        );

        CREATE TABLE IF NOT EXISTS goals (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL DEFAULT 1,
            name TEXT NOT NULL,
            current_amount REAL NOT NULL DEFAULT 0,
            target_amount REAL NOT NULL,
            deadline TEXT DEFAULT ''
        );

        CREATE TABLE IF NOT EXISTS settings (
            user_id INTEGER NOT NULL DEFAULT 1,
            key TEXT NOT NULL,
            value TEXT NOT NULL,
            PRIMARY KEY (user_id, key)
        );
    """)

    cur.execute("SELECT COUNT(*) FROM users")
    if cur.fetchone()[0] == 0:
        demo_pw = hash_password("BudgetWise123!")
        cur.execute(
            "INSERT INTO users (full_name, email, password_hash, created_at) VALUES (?, ?, ?, ?)",
            ("Alex Rivera", "demo@budgetwise.app", demo_pw, datetime.now().isoformat()),
        )
        demo_id = cur.lastrowid
        seed_user_data(cur, demo_id, include_demo_data=True)

    conn.commit()
    conn.close()


def get_current_user():
    auth_header = request.headers.get("Authorization", "")
    token = ""
    if auth_header.startswith("Bearer "):
        token = auth_header.split(" ", 1)[1].strip()
    if not token:
        token = request.args.get("token", "").strip()
    if not token:
        return None

    conn = get_db()
    cur = conn.cursor()
    cur.execute(
        """SELECT u.id, u.full_name, u.email, u.created_at
           FROM sessions s
           JOIN users u ON s.user_id = u.id
           WHERE s.token = ?""",
        (token,),
    )
    user_row = cur.fetchone()
    conn.close()
    return dict(user_row) if user_row else None


def require_auth(fn):
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        user = get_current_user()
        if not user:
            return jsonify({"error": "Authentication required"}), 401
        return fn(user, *args, **kwargs)
    return wrapper


# ==============================================================================
# Routes
# ==============================================================================

@app.route("/")
def index():
    return send_from_directory(PUBLIC_DIR, "index.html")


# --- Auth Endpoints ---
@app.route("/api/auth/register", methods=["POST"])
def register():
    data = request.get_json(force=True)
    full_name = (data.get("full_name") or "").strip()
    email = (data.get("email") or "").strip().lower()
    password = data.get("password") or ""

    if not full_name or not email or len(password) < 6:
        return jsonify({"error": "Name, valid email, and password (min 6 characters) are required."}), 400

    conn = get_db()
    cur = conn.cursor()
    cur.execute("SELECT id FROM users WHERE email = ?", (email,))
    if cur.fetchone():
        conn.close()
        return jsonify({"error": "An account with this email already exists."}), 409

    pw_hash = hash_password(password)
    cur.execute(
        "INSERT INTO users (full_name, email, password_hash, created_at) VALUES (?, ?, ?, ?)",
        (full_name, email, pw_hash, datetime.now().isoformat()),
    )
    user_id = cur.lastrowid
    seed_user_data(cur, user_id)

    token = secrets.token_urlsafe(32)
    cur.execute(
        "INSERT INTO sessions (token, user_id, created_at) VALUES (?, ?, ?)",
        (token, user_id, datetime.now().isoformat()),
    )
    conn.commit()
    conn.close()

    return jsonify({"token": token, "user": {"id": user_id, "full_name": full_name, "email": email}}), 201


@app.route("/api/auth/login", methods=["POST"])
def login():
    data = request.get_json(force=True)
    email = (data.get("email") or "").strip().lower()
    password = data.get("password") or ""

    conn = get_db()
    cur = conn.cursor()
    cur.execute("SELECT id, full_name, email, password_hash FROM users WHERE email = ?", (email,))
    user = cur.fetchone()

    if not user or not verify_password(password, user["password_hash"]):
        conn.close()
        return jsonify({"error": "Invalid email or password."}), 401

    token = secrets.token_urlsafe(32)
    cur.execute(
        "INSERT INTO sessions (token, user_id, created_at) VALUES (?, ?, ?)",
        (token, user["id"], datetime.now().isoformat()),
    )
    conn.commit()
    conn.close()

    return jsonify({"token": token, "user": {"id": user["id"], "full_name": user["full_name"], "email": user["email"]}})


@app.route("/api/auth/logout", methods=["POST"])
@require_auth
def logout(user):
    auth_header = request.headers.get("Authorization", "")
    token = auth_header.split(" ", 1)[1].strip() if auth_header.startswith("Bearer ") else ""
    if token:
        conn = get_db()
        cur = conn.cursor()
        cur.execute("DELETE FROM sessions WHERE token = ?", (token,))
        conn.commit()
        conn.close()
    return jsonify({"status": "logged_out"})


@app.route("/api/auth/me", methods=["GET"])
@require_auth
def auth_me(user):
    return jsonify({"user": user})


# --- Protected App Endpoints ---
@app.route("/api/state", methods=["GET"])
@require_auth
def get_state(user):
    uid = user["id"]
    month = request.args.get("month", "")
    conn = get_db()
    cur = conn.cursor()
    agg, budget_rows = collect_financials(cur, uid, month)

    cur.execute("SELECT value FROM settings WHERE user_id = ? AND key = 'currency'", (uid,))
    row = cur.fetchone()
    currency = row["value"] if row else "PHP"
    conn.close()

    advice, backend_used = evaluate_advice(agg)

    with open(RULES_PATH, "r", encoding="utf-8") as rf:
        rules_source = rf.read()

    return jsonify({
        "user": user,
        "transactions": agg["transactions"],
        "budgets": budget_rows,
        "goals": agg["goals"],
        "currency": currency,
        "summary": {
            "total_income": agg["total_income"],
            "total_expense": agg["total_expense"],
            "net_balance": agg["total_income"] - agg["total_expense"],
            "savings_rate": ((agg["total_income"] - agg["total_expense"]) / agg["total_income"] * 100.0)
            if agg["total_income"] > 0 else 0.0,
            "category_totals": agg["category_totals"],
            "essential": agg["essential"],
            "discretionary": agg["discretionary"],
            "fixed_bills": agg["fixed_bills"],
        },
        "advice": advice,
        "rules_source": rules_source,
        "prolog_native": PROLOG_AVAILABLE,
        "engine": {**engine_info(fact_count(_facts(agg))), "backend_used": backend_used},
    })


@app.route("/api/prolog/inspect", methods=["GET"])
@require_auth
def prolog_inspect(user):
    month = request.args.get("month", "")
    conn = get_db()
    cur = conn.cursor()
    agg, _budget_rows = collect_financials(cur, user["id"], month)
    conn.close()

    metrics = run_metrics(agg)
    advice, backend_used = evaluate_advice(agg)
    metrics.pop("_backend", None)

    with open(RULES_PATH, "r", encoding="utf-8") as rf:
        rules_source = rf.read()
    rule_count = len(re.findall(r"^advice\(", rules_source, flags=re.MULTILINE))

    return jsonify({
        "engine": {**engine_info(fact_count(_facts(agg))), "backend_used": backend_used, "rule_count": rule_count},
        "metrics": metrics,
        "advice_count": len(advice),
        "query_definitions": [
            {"name": key, "label": val["label"], "description": val["description"]}
            for key, val in QUERY_DEFS.items()
        ],
    })


@app.route("/api/prolog/query", methods=["GET"])
@require_auth
def prolog_query(user):
    name = request.args.get("name", "")
    month = request.args.get("month", "")
    conn = get_db()
    cur = conn.cursor()
    agg, _ = collect_financials(cur, user["id"], month)
    conn.close()

    result = run_query(name, agg)
    if result is None:
        return jsonify({"error": f"Unknown query '{name}'", "allowed": list(QUERY_DEFS.keys())}), 400
    return jsonify(result)


@app.route("/api/transactions", methods=["POST"])
@require_auth
def add_transaction(user):
    data = request.get_json(force=True)
    conn = get_db()
    cur = conn.cursor()
    cur.execute(
        "INSERT INTO transactions (user_id, date, description, category, type, amount, recurring, notes) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (
            user["id"],
            data.get("date", datetime.now().strftime("%Y-%m-%d")),
            data["description"].strip(),
            data["category"].strip(),
            data["type"],
            float(data["amount"]),
            data.get("recurring", "none"),
            data.get("notes", "").strip(),
        ),
    )
    new_id = cur.lastrowid
    conn.commit()
    conn.close()
    return jsonify({"id": new_id, "status": "created"}), 201


@app.route("/api/transactions/<int:tx_id>", methods=["PUT"])
@require_auth
def update_transaction(user, tx_id):
    data = request.get_json(force=True)
    conn = get_db()
    cur = conn.cursor()
    cur.execute(
        """UPDATE transactions
           SET date = ?, description = ?, category = ?, type = ?, amount = ?, recurring = ?, notes = ?
           WHERE id = ? AND user_id = ?""",
        (
            data["date"],
            data["description"].strip(),
            data["category"].strip(),
            data["type"],
            float(data["amount"]),
            data.get("recurring", "none"),
            data.get("notes", "").strip(),
            tx_id,
            user["id"],
        ),
    )
    conn.commit()
    conn.close()
    return jsonify({"status": "updated"})


@app.route("/api/transactions/<int:tx_id>", methods=["DELETE"])
@require_auth
def delete_transaction(user, tx_id):
    conn = get_db()
    cur = conn.cursor()
    cur.execute("DELETE FROM transactions WHERE id = ? AND user_id = ?", (tx_id, user["id"]))
    conn.commit()
    conn.close()
    return jsonify({"status": "deleted"})


@app.route("/api/transactions/apply-recurring", methods=["POST"])
@require_auth
def apply_recurring(user):
    conn = get_db()
    cur = conn.cursor()
    cur.execute("SELECT * FROM transactions WHERE user_id = ? AND recurring != 'none'", (user["id"],))
    recurring_rows = [dict(r) for r in cur.fetchall()]
    today_str = datetime.now().strftime("%Y-%m-%d")
    count = 0
    for r in recurring_rows:
        cur.execute(
            "INSERT INTO transactions (user_id, date, description, category, type, amount, recurring, notes) VALUES (?, ?, ?, ?, ?, ?, 'none', ?)",
            (user["id"], today_str, f"{r['description']} (Recurring)", r["category"], r["type"], r["amount"], r["notes"]),
        )
        count += 1
    conn.commit()
    conn.close()
    return jsonify({"status": "applied", "created_count": count})


@app.route("/api/budgets", methods=["POST"])
@require_auth
def upsert_budget(user):
    data = request.get_json(force=True)
    conn = get_db()
    cur = conn.cursor()
    cur.execute(
        """INSERT INTO budgets (user_id, category, monthly_limit) VALUES (?, ?, ?)
           ON CONFLICT(user_id, category) DO UPDATE SET monthly_limit = excluded.monthly_limit""",
        (user["id"], data["category"].strip(), float(data["monthly_limit"])),
    )
    conn.commit()
    conn.close()
    return jsonify({"status": "saved"})


@app.route("/api/budgets/<category>", methods=["DELETE"])
@require_auth
def delete_budget(user, category):
    conn = get_db()
    cur = conn.cursor()
    cur.execute("DELETE FROM budgets WHERE user_id = ? AND category = ?", (user["id"], category))
    conn.commit()
    conn.close()
    return jsonify({"status": "deleted"})


@app.route("/api/goals", methods=["POST"])
@require_auth
def create_goal(user):
    data = request.get_json(force=True)
    conn = get_db()
    cur = conn.cursor()
    cur.execute(
        "INSERT INTO goals (user_id, name, current_amount, target_amount, deadline) VALUES (?, ?, ?, ?, ?)",
        (
            user["id"],
            data["name"].strip(),
            float(data.get("current_amount", 0)),
            float(data["target_amount"]),
            data.get("deadline", ""),
        ),
    )
    conn.commit()
    conn.close()
    return jsonify({"status": "created"}), 201


@app.route("/api/goals/<int:goal_id>/deposit", methods=["POST"])
@require_auth
def deposit_goal(user, goal_id):
    data = request.get_json(force=True)
    amount = float(data.get("amount", 0))
    conn = get_db()
    cur = conn.cursor()
    cur.execute(
        "UPDATE goals SET current_amount = current_amount + ? WHERE id = ? AND user_id = ?",
        (amount, goal_id, user["id"]),
    )
    conn.commit()
    conn.close()
    return jsonify({"status": "deposited"})


@app.route("/api/goals/<int:goal_id>", methods=["DELETE"])
@require_auth
def delete_goal(user, goal_id):
    conn = get_db()
    cur = conn.cursor()
    cur.execute("DELETE FROM goals WHERE id = ? AND user_id = ?", (goal_id, user["id"]))
    conn.commit()
    conn.close()
    return jsonify({"status": "deleted"})


@app.route("/api/settings/currency", methods=["POST"])
@require_auth
def set_currency(user):
    data = request.get_json(force=True)
    conn = get_db()
    cur = conn.cursor()
    cur.execute(
        "INSERT OR REPLACE INTO settings (user_id, key, value) VALUES (?, 'currency', ?)",
        (user["id"], data["currency"]),
    )
    conn.commit()
    conn.close()
    return jsonify({"status": "updated"})


@app.route("/api/export/csv", methods=["GET"])
@require_auth
def export_csv(user):
    conn = get_db()
    cur = conn.cursor()
    cur.execute(
        "SELECT date, description, category, type, amount, recurring, notes FROM transactions WHERE user_id = ? ORDER BY date DESC",
        (user["id"],),
    )
    rows = cur.fetchall()
    conn.close()

    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["date", "description", "category", "type", "amount", "recurring", "notes"])
    for r in rows:
        writer.writerow([r["date"], r["description"], r["category"], r["type"], r["amount"], r["recurring"], r["notes"]])

    return Response(
        output.getvalue(),
        mimetype="text/csv",
        headers={"Content-Disposition": "attachment; filename=budgetwise_transactions.csv"},
    )


@app.route("/api/import/csv", methods=["POST"])
@require_auth
def import_csv(user):
    if "file" not in request.files:
        return jsonify({"error": "No file uploaded"}), 400
    f = request.files["file"]
    stream = io.StringIO(f.stream.read().decode("utf-8-sig"))
    reader = csv.DictReader(stream)

    conn = get_db()
    cur = conn.cursor()
    imported = 0
    for row in reader:
        try:
            cur.execute(
                "INSERT INTO transactions (user_id, date, description, category, type, amount, recurring, notes) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    user["id"],
                    row.get("date", datetime.now().strftime("%Y-%m-%d")).strip(),
                    row.get("description", "Imported Entry").strip(),
                    row.get("category", "General").strip(),
                    row.get("type", "expense").strip().lower(),
                    float(row.get("amount", 0)),
                    row.get("recurring", "none").strip().lower(),
                    row.get("notes", "").strip(),
                ),
            )
            imported += 1
        except Exception:
            continue
    conn.commit()
    conn.close()
    return jsonify({"status": "imported", "count": imported})


init_db()

if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5050, debug=False)
