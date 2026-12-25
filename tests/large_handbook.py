"""A company handbook of 600 passages, and questions that use other words than it does."""

from __future__ import annotations

# (the policy, how an employee might ask)
POLICIES: list[tuple[str, str]] = [
    ("Employees receive twenty-five days of paid annual vacation per calendar year, pro rata for part-time staff.", "how much holiday do I get"),
    ("Unused vacation entitlement of up to five days carries over until 31 March and then expires.", "Do I lose my leftover time off?"),
    ("New parents are entitled to sixteen weeks of fully paid parental leave, to be taken within the first year.", "we're expecting a baby, how long can I stay home"),
    ("Following the death of a close relative, up to five days of compassionate leave are granted.", "my grandmother passed away, can I be off for the funeral"),
    ("Absence due to illness must be notified to the line manager before 10:00 on the first day.", "I feel sick, who do I tell and by when"),
    ("A medical certificate is required for any sickness absence exceeding three consecutive days.", "when do I need a doctor's note"),
    ("Hotel accommodation is reimbursed up to 180 USD per night, or 250 USD in London and New York.", "what's the most I can spend on a room when travelling"),
    ("Meals during business trips are reimbursed up to 60 USD per day; alcohol is excluded.", "can I claim dinner while I'm away for work"),
    ("Expense claims must be submitted in Expensify with receipts within sixty days of the purchase.", "how do I get my money back for something I bought for work"),
    ("Use of a private vehicle for business journeys is compensated at 0.45 USD per kilometre.", "do you pay for petrol if I drive my own car to a client"),
    ("Flights under six hours are booked in economy class; longer flights may be booked in premium economy.", "am I allowed to fly business to Berlin"),
    ("Passwords must contain at least fourteen characters and are changed every 180 days.", "how long does my login secret have to be"),
    ("Accounts are locked for thirty minutes after five failed sign-in attempts.", "I typed it wrong too many times and now it won't let me in"),
    ("Suspicious messages should be forwarded to phishing@company.example and must not be opened.", "got a weird email asking me to click something"),
    ("Lost or stolen devices must be reported to the security desk within one hour so that they can be wiped.", "someone nicked my phone on the train"),
    ("Multi-factor authentication is moved to a new handset through the self-service portal under Security.", "bought a new mobile, how do I transfer the codes app"),
    ("Remote work is possible on up to three days per week by agreement with the team lead.", "can I do my job from home"),
    ("Working from another country is limited to thirty days per year for tax and insurance reasons.", "is it ok to spend a month in Spain with my laptop"),
    ("The company contributes 600 USD once towards a desk, chair or screen for the home office.", "will you help me buy furniture for my flat to work on"),
    ("Laptops are replaced after four years, or earlier when repair costs exceed half of the purchase price.", "my computer is really old, when do I get a new one"),
    ("Software that is not in the catalogue requires a security review, which takes about ten working days.", "I want to use a tool that isn't on the approved list"),
    ("Visitors must be registered one day in advance and be accompanied at all times inside the building.", "my friend wants to see the office, what do I have to do"),
    ("Dogs are welcome on the ground floor on Fridays, provided that colleagues in the room agree.", "can I bring my pet in"),
    ("Children may only be on the premises during the family day in July or in an emergency.", "my babysitter cancelled, may I take my son to work"),
    ("Parking spaces are allocated by lottery every quarter; the monthly charge is 40 USD.", "where can I leave my car and what does it cost"),
    ("The company covers seventy percent of a public transport pass, applied for through payroll.", "is my train ticket subsidised"),
    ("Every employee has a training budget of 1,500 USD per year for courses, books and conferences.", "who pays if I want to learn something new"),
    ("Referring a candidate who completes the probation period is rewarded with 2,000 USD.", "do I get something if a mate of mine is hired"),
    ("The probation period lasts three months, with a notice period of two weeks on either side.", "I just started, how quickly could they let me go"),
    ("After probation the notice period is three months to the end of a month.", "how far ahead do I have to say that I'm quitting"),
    ("Salaries are paid on the 25th of each month, or on the last banking day before it.", "when does the money arrive on my account"),
    ("Changes of bank details are entered in PeopleHub by the 10th to take effect in the same month.", "I switched to another bank, how do I still get paid"),
    ("Overtime must be approved beforehand and is compensated with time off within three months.", "I stayed late all week, do I get anything for it"),
    ("Performance reviews take place in March and September, together with the salary review.", "when can I talk about a raise"),
    ("Harassment and discrimination can be reported confidentially to the ombudsperson or anonymously by hotline.", "a colleague keeps making nasty comments about me"),
    ("Side jobs need written consent and must not compete with the business of the company.", "may I work somewhere else on weekends"),
    ("Gifts from suppliers worth more than 50 USD must be declined or handed to the compliance team.", "a vendor sent me an expensive bottle of wine"),
    ("Social media posts about unreleased products are prohibited; share only published announcements.", "can I tweet about what we're building"),
    ("In case of fire, leave by the stairs, do not use the lifts, and gather at the car park assembly point.", "the alarm is ringing, where do we go"),
    ("The company matches donations to registered charities up to 500 USD per person and year.", "I gave to a good cause, does work add something"),
]

_AREAS = [
    "warehouse", "laboratory", "canteen", "reception", "print shop", "data centre", "call centre", "archive",
    "workshop", "studio", "showroom", "loading dock", "clean room", "library", "test track", "greenhouse",
    "server hosting", "customer billing", "supplier audit", "brand design", "product photography", "press relations",
    "investor reporting", "contract drafting", "patent filing", "market research", "trade fair", "newsletter",
    "translation", "packaging", "returns handling", "quality control", "spare parts", "fleet maintenance",
    "forklift", "crane", "chemical storage", "waste disposal", "recycling", "energy monitoring", "water treatment",
    "roof maintenance", "window cleaning", "gardening", "post room", "courier", "customs clearance",
]
_RULES = [
    "The {a} team meets every Monday at nine to plan the week and records its decisions in the shared log.",
    "Requests concerning {a} are answered within two working days by the coordinator named on the intranet.",
    "Equipment used for {a} is inspected twice a year, and the inspection report is kept for ten years.",
    "The yearly budget for {a} is prepared in October and approved by the finance committee in December.",
    "New staff in {a} complete a safety briefing before their first shift and repeat it every twelve months.",
    "Documents about {a} are classified as internal and may be shared with partners under a signed agreement.",
    "Outside working hours, urgent {a} matters are handled by the duty manager listed on the notice board.",
    "Suppliers for {a} are chosen from at least three written offers and reviewed every second year.",
    "Key figures for {a} are published on the dashboard on the fifth working day of each month.",
    "Changes to the {a} process are proposed by form, tested for two weeks and then announced to all sites.",
    "The {a} area is closed between Christmas and New Year; stock and keys are handed to the site office.",
    "Improvement ideas for {a} are collected in a box at the entrance and discussed once per quarter.",
]
_OTHER = [rule.format(a=area) for area in _AREAS for rule in _RULES]


def handbook(passages: int = 600) -> list[dict[str, str]]:
    """The policies spread evenly over a handbook of this length, in ten documents."""
    texts = _OTHER[: passages - len(POLICIES)]
    step = len(texts) // len(POLICIES)
    for i, (policy, _) in enumerate(POLICIES):
        texts.insert(i * (step + 1), policy)
    size = len(texts) // 10
    return [{"title": f"Handbook part {n + 1}", "content": "\n\n".join(texts[n * size : None if n == 9 else (n + 1) * size])}
            for n in range(10)]

# A second question for each policy, in the same order. Written before the search was
# tuned with the questions above and used only to confirm the result.
CONFIRMING: list[str] = [
    "number of days I can take off per year", "what happens in April to days I didn't take",
    "my wife is giving birth in May, how much time do I have with the baby", "a death in the family, do I still have to come in",
    "woke up with a fever, how do I let people know", "do I have to see a physician if I'm off for a week",
    "is a 220 dollar room in Manchester ok", "food costs on a work trip", "bought a keyboard with my own card, how do I get reimbursed",
    "I drove to the customer myself, can I charge the miles", "long haul to Tokyo, which seat can I book",
    "rules for choosing a new password", "my account is blocked, how long until I can try again",
    "I think this mail is a scam", "left my laptop in a taxi", "new phone, authenticator doesn't work any more",
    "how many days a week do I need to be in the office", "can I work from my parents' house abroad this summer",
    "money for a proper chair at home", "my notebook is five years old and slow",
    "the app I need isn't offered in the store", "a guest is coming tomorrow, what's needed",
    "are animals allowed", "school is closed today, can my daughter sit next to me", "is there a garage I can use",
    "do you pay towards my bus pass", "I'd like to attend a conference", "bonus for recommending a former colleague",
    "how long am I on trial", "I found another job, when could I leave", "which day is payday",
    "update my IBAN", "extra hours last weekend, are they paid", "when is my appraisal",
    "I'm being bullied by my boss", "can I freelance in the evening", "a client offered me concert tickets",
    "am I allowed to post pictures of the prototype", "what to do when there's smoke in the building",
    "charity giving, is there a top-up",
]
