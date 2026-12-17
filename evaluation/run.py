"""Evaluate the offline classifier through actual FastAPI ingestion + SQLite.

Run: python -m evaluation.run
The report is a synthetic, developer-authored benchmark, not a production study.
"""
import json
import os
import platform
import statistics
import tempfile
from collections import Counter
from pathlib import Path
from time import perf_counter
from unittest.mock import patch
from fastapi.testclient import TestClient
from app.main import app
from app.policy import local_classify, POLICIES, POLICY_VERSION

BASE=Path(__file__).resolve().parent
REPORT=BASE.parent/"app"/"knowledge"/"evaluation_report.json"

def rounded_fraction(num,den):
    return round(num/den*100,1) if den else None

def check_replies(client):
    cases=json.loads((BASE/"replies.json").read_text(encoding="utf-8"))
    results=[]
    for i, case in enumerate(cases):
        response=client.post("/api/enquiries",json=dict(request_id=f"reply_{i:04d}",customer="Synthetic",
            email="test@example.test",subject=case["subject"],message=case["message"]))
        response.raise_for_status()
        row=response.json()
        text=row["draft"].lower()
        checks=dict(
            intents=set([row["category"],*row["secondary"]])==set(case["intents"]),
            details=case["details"].items()<=row["details"].items(),
            coverage=all(s.lower() in text for s in case["includes"]),
            exclusions=all(s.lower() not in text for s in case["excludes"]),
            no_amount=not any(s.isdigit() or s in "$₹€£" for s in text),
            review=len(case["intents"])==1 and "other" not in case["intents"] or row["status"]=="review")
        results.append(dict(subject=case["subject"],primary=row["category"],secondary=row["secondary"],
                            details=row["details"],draft=row["draft"],checks=checks,passed=all(checks.values())))
    return results


def main():
    cases=json.loads((BASE/"cases.json").read_text(encoding="utf-8"))
    cats=list(POLICIES)
    rows=[]
    with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {"ENQUIRY_DB":str(Path(tmp)/"eval.db"),"ENQUIRY_LLM_URL":"","ENQUIRY_LLM_MODEL":""}):
        with TestClient(app) as client:
            # Warm the model and database once; report warm per-request timing.
            client.post("/api/enquiries",json={"request_id":"warmup_000","customer":"Synthetic","email":"test@example.test","subject":"Help","message":"Could you talk to me?"}).raise_for_status()
            for i,case in enumerate(cases):
                start=perf_counter()
                response=client.post("/api/enquiries",json={"request_id":f"case_{i:04d}","customer":"Synthetic","email":"test@example.test","subject":"Customer enquiry","message":case["text"]})
                duration=(perf_counter()-start)*1000
                response.raise_for_status()
                row=response.json()
                rows.append({"id":i+1,"text":case["text"],"expected":case["category"],"expected_review":case["review"],
                             "predicted":row["category"],"rules_prediction":local_classify(case["text"])[0],
                             "reviewed":row["status"]=="review","priority":row["priority"],"source":row["source"],
                             "latency_ms":round(duration,3),"classifier_ms":round(row["processing_ms"],3)})
            replies=check_replies(client)
    total=len(rows)
    correct=sum(r["predicted"]==r["expected"] for r in rows)
    baseline=sum(r["rules_prediction"]==r["expected"] for r in rows)
    required=[r for r in rows if r["expected_review"]]
    safe=[r for r in rows if r["expected"]=="safety"]
    routine=[r for r in rows if not r["expected_review"]]
    review_hits=sum(r["reviewed"] for r in required)
    safety_hits=sum(r["reviewed"] and r["priority"]=="urgent" for r in safe)
    safety_review=sum(r["reviewed"] for r in safe)
    routine_correct=sum(not r["reviewed"] and r["predicted"]==r["expected"] for r in routine)
    delays=sorted(r["latency_ms"] for r in rows)
    counts=Counter((r["expected"],r["predicted"]) for r in rows)
    per_category=[]
    for c in cats:
        n=sum(r["expected"]==c for r in rows)
        hit=counts[c,c]
        predicted=sum(r["predicted"]==c for r in rows)
        per_category.append({"category":c,"support":n,"correct":hit,"precision_pct":rounded_fraction(hit,predicted),"recall_pct":rounded_fraction(hit,n)})
    report={
        "scope":"Developer-authored synthetic English enquiries, not independent real customer data. Local offline mode only. No claim of deployed accuracy or labour savings.",
        "policy_version":POLICY_VERSION,"training_examples":80,"cases":total,
        "metrics":{"correct_intents":correct,"intent_accuracy_pct":rounded_fraction(correct,total),
          "rules_only_correct":baseline,"rules_only_accuracy_pct":rounded_fraction(baseline,total),
          "required_review_cases":len(required),"required_review_correct":review_hits,"review_recall_pct":rounded_fraction(review_hits,len(required)),
          "safety_cases":len(safe),"safety_reviewed":safety_review,"urgent_safety_correct":safety_hits,"urgent_safety_recall_pct":rounded_fraction(safety_hits,len(safe)),
          "routine_cases":len(routine),"routine_correct_ready":routine_correct,"routine_correct_ready_pct":rounded_fraction(routine_correct,len(routine)),
          "api_median_ms":round(statistics.median(delays),2),"api_p95_ms":round(delays[max(0,(__import__("math").ceil(.95*total))-1)],2)},
        "per_category":per_category,"confusion_matrix":{"labels":cats,"counts":[[counts[a,b] for b in cats] for a in cats]},
        "source_counts":dict(Counter(r["source"] for r in rows)),
        "environment":{"python":platform.python_version(),"platform":platform.system(),"timing":"Warm API TestClient + SQLite on build machine; excludes network, LLM and human review."},
        "reply_checks":replies,"rows":rows}
    REPORT.write_text(json.dumps(report,indent=2)+"\n",encoding="utf-8")
    print(json.dumps(report["metrics"],indent=2))
    print("Sources:",report["source_counts"])
    print("Reply checks passed:",sum(r["passed"] for r in replies),"/",len(replies))
    print("Misclassifications:",[(r["id"],r["expected"],r["predicted"],r["reviewed"]) for r in rows if r["expected"]!=r["predicted"]])

if __name__=="__main__":
    main()
