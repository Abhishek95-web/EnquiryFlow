"""Load fictional demo enquiries, safely repeatable."""
from time import perf_counter
from . import store
from .classifier import classify

SAMPLES = [
    ("demo_booking", "Maya Desai", "maya@example.test", "Book washing machine service", "My washing machine is making a loud noise. Can I book a technician visit this week?"),
    ("demo_pricing", "Arjun Rao", "arjun@example.test", "Refrigerator repair estimate", "How much would it cost to repair a fridge that is not cooling?"),
    ("demo_status", "Neha Shah", "neha@example.test", "Repair job status", "Can you check the status of repair job FD-1052?"),
    ("demo_refund", "Vikram Joshi", "vikram@example.test", "Request for refund", "I was charged twice. Please review my invoice FD-824 and refund the extra payment."),
    ("demo_ambiguity", "Isha Patil", "isha@example.test", "Need help", "Something happened yesterday and I need your help."),
    ("demo_safety", "Rohan Mehta", "rohan@example.test", "Sparks from appliance", "I noticed sparks coming from the microwave."),
]

def main():
    store.init()
    for key, customer, email, subject, message in SAMPLES:
        data = dict(request_id=key, customer=customer, email=email, subject=subject, message=message)
        eid, created = store.create(data)
        if created:
            start=perf_counter()
            decision=classify(subject + "\n" + message)
            store.complete(eid,decision,1,(perf_counter()-start)*1000)
    print("Fictional demo enquiries loaded.")

if __name__ == "__main__":
    main()
