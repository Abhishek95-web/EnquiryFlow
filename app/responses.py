"""Offline response composition. Only controlled vocabulary enters generated prose."""
import json
import re

from .policy import POLICIES, SUSPICIOUS, intent_hits, normalized

APPLIANCES = {
    "refrigerator": r"fridge|refrigerator",
    "TV": r"tv|television",
    "washing machine": r"washing machine|washer",
    "air conditioner": r"air conditioner|ac unit|a/c|ac",
    "water heater": r"water heater|geyser",
    "microwave": r"microwave", "oven": r"oven", "dishwasher": r"dishwasher",
    "freezer": r"freezer", "dryer": r"dryer", "mixer": r"mixer",
}
ISSUES = {
    "cooling problem": r"(?:not|isn't|isnt|stopped|no longer|poor) cooling|won't cool|doesn't cool|not cold|no cooling",
    "power problem": r"(?:won't|doesn't|will not|not|cannot|can't) (?:turn|switch|power|come)(?:ing)? on|no power|dead",
    "display problem": r"no (?:picture|display)|(?:blank|black|broken|cracked) screen|screen (?:is )?(?:black|blank|flickering|cracked)|no video",
    "sound problem": r"no (?:sound|audio)",
    "water leak": r"water leak(?:ing|s)?|leak(?:ing|s)? water",
    "drainage problem": r"won't drain|not draining|doesn't drain",
    "heating problem": r"not heating|won't heat|no hot water",
    "unusual noise": r"(?:loud|strange|unusual) noise|noisy|rattling",
    "reported fault": r"not working|stopped working|doesn't work|won't start|not starting|not fixed|still broken|broken again",
}
DATE = re.compile(r"\b(?:day after tomorrow|tomorrow|today|tonight|(?:next |this )?"
                  r"(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday)|"
                  r"\d{1,4}[-/]\d{1,2}(?:[-/]\d{1,4})?|"
                  r"\d{1,2}(?:st|nd|rd|th)? (?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|"
                  r"jul(?:y)?|aug(?:ust)?|sep(?:tember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?))"
                  r"(?: (?:morning|afternoon|evening))?\b")
REFERENCE = re.compile(r"\b(?:job|order|invoice|booking|repair|reference|ref)\s*(?:number|no\.?|id|reference|ref)?"
                       r"\s*[:#-]?\s*(?:[a-z]{1,6}-?)?\d{2,12}\b|\bfd-\d+\b")


def newest(text):
    """Exclude common quoted reply sections from intent and detail extraction."""
    return re.split(r"(?im)^(?:[ \t]*>|on [^\n]{1,500}wrote:\s*$|-+original message-+)",text,1)[0].strip()


def extract(text):
    text = normalized(text)
    details = {}
    for field, patterns in (("appliance",APPLIANCES),("issue",ISSUES)):
        for label, pattern in patterns.items():
            if re.search(r"\b(?:"+pattern+r")\b", text):
                details[field] = label
                break
    date = DATE.search(text)
    if date:
        details["requested_date"] = date[0]
    if re.search(r"\b(?:urgent(?:ly)?|asap|immediately|as soon as possible|emergency)\b", text.replace("not urgent","")):
        details["urgency"] = "urgent"
    if re.search(r"\b(?:earliest|first available|soonest|as soon as possible|asap)\b", text):
        details["earliest"] = True
    if REFERENCE.search(text):
        details["reference"] = True
    if re.search(r"\b(?:postal code|zip code|pin code|pincode|service area|my area|my location)\s*(?:is|:)?\s+\w+",text):
        details["area"] = True
    if re.search(r"\b(?:refund|money back)\b", text):
        details["refund"] = True
    if re.search(r"\b(?:warranty|guarantee|guaranteed)\b",text):
        details["warranty"] = True
    return details


def history(c, row):
    # Restrict contextual drafting more tightly than the visible RFC conversation.
    return c.execute("""SELECT subject,message,category,responded_at,created_at FROM enquiries
        WHERE conversation=? AND lower(email)=lower(?) AND gmail_account IS ? AND gmail_thread IS ?
        AND rowid < (SELECT rowid FROM enquiries WHERE id=?)
        ORDER BY rowid DESC LIMIT 6""",
        (row["conversation"],row["email"],row["gmail_account"],row["gmail_thread"],row["id"]))


def context(c, row, primary):
    body = newest(row["message"])
    followup = bool(re.match(r"(?i)^\s*(?:re|fw|fwd):",row["subject"]))
    text = normalized(("" if followup else row["subject"]+" ")+body)
    if SUSPICIOUS.search(text) or SUSPICIOUS.search(row["subject"]):
        return [], {}, False
    details = extract(text)
    hits = intent_hits(text)
    if followup and not hits:
        hits = intent_hits(normalized(row["subject"]))
    inherited = False
    if primary!="safety":
        for older in history(c,row):
            previous = normalized(older["subject"]+" "+newest(older["message"]))
            if SUSPICIOUS.search(previous) or older["category"]=="safety":
                break
            facts = extract(previous)
            if details.get("appliance") and facts.get("appliance") not in (None,details["appliance"]):
                break
            for key in ("appliance","issue","reference","area"):
                if key in facts and key not in details:
                    details[key] = facts[key]
                    inherited = True
            if not older["responded_at"] and primary in ("other","pricing","booking") and older["category"] in ("booking","pricing"):
                earlier_intents = intent_hits(previous)
                for key in ("booking","pricing"):
                    if key in earlier_intents and key not in hits and key != primary:
                        hits[key] = 1
                        inherited = True
            if older["responded_at"]:
                break
    return [k for k in hits if k != primary], details, inherited


def compose(cfg, primary, secondary, details, inherited):
    paragraphs = []
    missing = []
    intents = [primary,*secondary]
    appliance, issue = details.get("appliance"),details.get("issue")
    if primary!="safety" and (appliance or issue):
        subject = f"your {appliance}" if appliance else "your appliance"
        concern = f"the {issue} with {subject}" if issue else subject
        prefix = "Thank you for the update about" if inherited else "Thank you for contacting us about"
        paragraphs.append(f"{prefix} {concern}.")
    if details.get("urgency") and primary!="safety":
        paragraphs.append("I understand this is urgent.")

    for key in intents:
        template = cfg["categories"][key]
        # Honor operator-authored templates verbatim. Never infer terms from free text.
        custom = any(template[k] != getattr(POLICIES[key], k) for k in ("draft","facts"))
        if custom or key=="safety" or (not secondary and not details and not inherited):
            paragraphs.append(template["draft"])
        elif key in ("booking","pricing"):
            if not appliance:
                missing.append("the appliance type")
            if not issue:
                missing.append("a brief description of the fault")
            if key=="pricing":
                paragraphs.append("An estimate depends on the diagnosis and any parts needed. "
                                  "The estimate needs your approval before repair work can begin.")
            else:
                date = details.get("requested_date")
                preference = "the earliest available appointment" if details.get("earliest") else "a service visit"
                if date:
                    if date.startswith("day after"):
                        preference += " the "+date
                    else:
                        preference += (" " if date.startswith(("tomorrow","today","tonight","next ","this ")) else " on ")+date
                paragraphs.append(f"You requested {preference}. A member of our team needs to check availability "
                                  "before an appointment can be confirmed.")
                if not details.get("area"):
                    missing.append("your service area")
                if not date and not details.get("earliest"):
                    missing.append("your preferred appointment time")
        elif key=="complaint":
            paragraphs.append("I'm sorry about your experience. Your complaint needs review by customer care.")
            if not issue:
                missing.append("a brief description of what happened")
        elif key=="billing":
            concern = "refund request" if details.get("refund") else "billing concern"
            paragraphs.append(f"Our billing team needs to review your {concern}. Please leave out card and banking details.")
        elif key=="status":
            paragraphs.append("Our service team needs to verify the current repair status before giving an update.")
        elif key=="cancellation":
            paragraphs.append("A staff member needs to confirm any booking change. No change has been made.")
            missing.append("the booking reference and requested change" if not details.get("reference") else "the requested change")
        elif key=="other" and not secondary:
            missing.append("what you would like help with")
            if not appliance:
                missing.append("the appliance or service involved")
            if appliance and not issue:
                missing.append("what is going wrong")

    if (details or secondary or inherited) and not details.get("reference"):
        for key in ("billing","complaint","status"):
            if key in intents and cfg["categories"][key]["draft"]==POLICIES[key].draft:
                missing.append("your job or invoice reference" if "billing" in intents else "your job reference")
                break
    if details.get("warranty"):
        paragraphs.append("Warranty terms would need to be verified separately.")
    if missing:
        items = list(dict.fromkeys(missing))
        question = ", ".join(items[:-1])+" and "+items[-1] if len(items)>1 else items[0]
        paragraphs.append(f"Could you please share {question}?")
    return "Hello,\n\n"+"\n\n".join(paragraphs)+"\n\nRegards,\n"+cfg["business"]+" Support"


def prepare(c,row,values,cfg):
    secondary, details, inherited = context(c,row,values["category"])
    values["context"] = json.dumps(dict(secondary=secondary,details=details,history_used=inherited))
    if secondary or inherited or details.get("urgency") or details.get("warranty"):
        values["status"] = "review"
        if inherited:
            values["explanation"] += " Check details taken from earlier messages."
    if details.get("urgency") and values["priority"]=="normal":
        values["priority"] = "high"
    draft = compose(cfg,values["category"],secondary,details,inherited)
    if len(draft)>4000:
        values["status"] = "review"
        values["explanation"] += " Combined templates exceed the reply limit. Review all policies and write the reply."
        draft = ""
    values["draft"] = draft
