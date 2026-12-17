"""Small trainable offline Multinomial Naive Bayes intent model.

Uses word and bigram counts, Laplace smoothing, and a conservative abstention
criterion. No external package/API, no private training data.
"""
import json
import math
import re
from collections import Counter
from functools import lru_cache
from pathlib import Path
from .policy import normalized

STOP = set("a an the to is are am was were be been of in on for from at with by and or but can could would should you your my i me it this that please do did have has had not so what when how where some any let know about".split())

def features(text):
    tokens = [w for w in re.findall(r"[a-z]+", normalized(text)) if w not in STOP]
    return tokens + [a+"_"+b for a,b in zip(tokens,tokens[1:])]

@lru_cache(maxsize=1)
def fit():
    corpus=json.loads((Path(__file__).parent/"knowledge"/"training.json").read_text(encoding="utf-8"))
    counts={cat:Counter(t for doc in docs for t in features(doc)) for cat,docs in corpus.items()}
    vocab=set().union(*(set(c) for c in counts.values()))
    return counts,vocab,{cat:sum(c.values()) for cat,c in counts.items()}

def predict(text):
    """Return label and approximate posterior, or ('other', score) if abstaining."""
    counts,vocab,totals=fit()
    tokens=Counter(f for f in features(text) if f in vocab)
    if len(tokens)<2:
        return "other",0.0
    scores={cat:sum(n*math.log((c[t]+1)/(totals[cat]+len(vocab))) for t,n in tokens.items()) for cat,c in counts.items()}
    top=max(scores.values())
    weights={cat:math.exp(score-top) for cat,score in scores.items()}
    total=sum(weights.values())
    ranked=sorted(((cat,w/total) for cat,w in weights.items()),key=lambda x:x[1],reverse=True)
    (label,p),(_,second)=ranked[:2]
    # Deliberately conservative; these probabilities are not calibrated.
    if p<0.45 or p-second<0.15:
        return "other",p
    return label,p
