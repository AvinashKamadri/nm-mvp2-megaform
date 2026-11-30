"""MVP 2 question bank: the opener, entry details, eligibility facts and the pilot mega questions.

Prompts are plain language. Explain texts follow Stevie's winning-entry advice: be modest and specific,
tell a few accomplishments well, back every claim with evidence, and count only achievements since
January 1, 2025 (the ABA 2027 eligibility period starts then). `{nominee}` is replaced with the nominee's name.
"""
from dataclasses import dataclass, field

WINDOW_START_YEAR = 2025
WINDOW_TEXT = "January 1, 2025"

TOPICS = [
    ("nominee", "Who you're nominating"),
    ("details", "Entry details"),
    ("eligibility", "Eligibility"),
    ("achievements", "Achievements"),
    ("story", "Background and significance"),
    ("product", "Product or service"),
    ("evidence", "Evidence"),
]

NOMINEE_TYPES = [
    ("organization", "An organization"),
    ("individual", "A person"),
    ("team", "A team or department"),
    ("product", "A product or service"),
]

SECTOR_LABELS = {
    "business_products": "Products for businesses",
    "business_services": "Services for businesses",
    "consumer_products": "Products for consumers",
    "consumer_services": "Services for consumers",
    "tech_hardware": "Technology hardware",
    "tech_services": "Technology services",
    "tech_software": "Software",
    "tech_other": "Other technology",
    "association_government_nonprofit": "Association, government or non-profit",
}


TECH_SEGMENT_LABELS = {"hardware": "Hardware or peripherals", "services": "Technology services",
                       "software": "Software", "other": "Other technology", "none": "Not a technology business"}
# Industries where the technology segment question is relevant.
TECH_INDUSTRIES = {"Computer Hardware", "Computer Services", "Computer Software", "Cybersecurity", "Electronics",
                   "Internet/New Media", "Telecommunications", "E-commerce", "Gaming & Esports"}


def sector_label(s):
    return SECTOR_LABELS.get(s) or s.replace("_", " ").capitalize()


# Entry details (A1-A11). Employees and industry are asked as eligibility questions and reused here.
ENTRY_FIELDS = [
    ("name", "Nominee name", "The person, organization, team or product being nominated", True),
    ("organization_name", "Organization name", "", True),
    ("organization_city", "City", "", True),
    ("organization_state", "State (if any)", "Two-letter code, e.g. OH", False),
    ("organization_country", "Country", "Two-letter code, e.g. US", True),
    ("organization_description", "What the organization does (one line)", "", True),
    ("org_website_url", "Website (optional)", "", False),
    ("email", "Contact email for this nomination", "", True),
]


@dataclass
class Question:
    id: str
    topic: str
    kind: str                 # multi | entry | yesno | number | choice | long | text | files
    prompt: str
    explain: str
    stage: int = 0            # 0 setup, 1-3 pilot stages, 4 evidence
    why: str = ""             # why we ask (eligibility questions)
    depth: tuple = ()         # gap checks: number, date, comparison, evidence, detail
    detail_min: int = 0       # "detail" gap below this many characters
    micro: list = field(default_factory=list)   # fallback Help-me-answer questions
    example: str = ""         # fallback example, always for a made-up nominee
    placeholder: str = ""
    optional: bool = False    # optional on every form (J1, J2)


Q = {}


def _q(**kw):
    q = Question(**kw)
    Q[q.id] = q
    return q


# ---- setup ---------------------------------------------------------------------------------------
_q(id="opener", topic="nominee", kind="multi",
   prompt="Who or what would you like to nominate? Pick one or more.",
   explain="Stevie categories are written for different kinds of nominees: organizations, people, teams, "
           "and products or services. Knowing which you have tells me which questions matter and which "
           "categories you can enter. You can pick more than one, for example a founder and her team.")
_q(id="entry", topic="details", kind="entry",
   prompt="Please check the entry details. Stevie needs these on every nomination.",
   explain="These go on every nomination you save: who the nominee is, where the organization is based, "
           "what it does and a contact email. Stevie asks for anything else (like a shipping address) later.")
_q(id="usa", topic="eligibility", kind="yesno",
   prompt="Does {nominee} (or its organization) have operations in the USA?",
   why="The American Business Awards are open to organizations with operations in the USA.",
   explain="The American Business Awards are for organizations with operations in the USA, and for people "
           "and products from those organizations. Where you are based as the person filling this in "
           "doesn't matter.")
_q(id="employees", topic="eligibility", kind="number",
   prompt="About how many employees does the organization have?",
   why="Some categories are split by size (for example up to 100, 101 to 2,500, and more).",
   explain="Company-of-the-year categories are split by size, so the number of employees decides which "
           "of them you can enter. A rough number is fine.")
_q(id="revenue", topic="eligibility", kind="money",
   prompt="Roughly what was the organization's annual revenue, in US dollars?",
   why="Company of the Year size bands also use revenue (for example up to $10 million for Small).",
   explain="Stevie's Company of the Year categories are split into Small, Medium-size and Large by employees "
           "and revenue together. A rough figure is fine; skip it and those categories show as 'needs check'.")
_q(id="industry", topic="eligibility", kind="choice",
   prompt="Which industry fits the organization best?",
   why="Many categories are for one industry, so this decides which of them fit.",
   explain="Many categories are for a single industry. Pick the closest one; if none fits, choose "
           "'Not listed' and I'll show those categories as 'needs check' instead of guessing.")
_q(id="sector", topic="eligibility", kind="choice",
   prompt="What does the organization mainly sell?",
   why="A few categories are only for business-to-business, consumer, technology or non-profit organizations.",
   explain="A few categories are limited to one sector, such as consumer services or business products. "
           "This only decides those few categories.")
_q(id="tech_segment", topic="eligibility", kind="choice",
   prompt="Which kind of technology best describes the organization's work?",
   why="A few technology categories are split into hardware, services, software and other.",
   explain="Tech Startup and Tech Innovator of the Year are split by technology segment. This only decides "
           "those few categories.")
_q(id="gender", topic="eligibility", kind="choice",
   prompt="A few categories are only for women (for example Best Female Entrepreneur). Is {nominee} a woman?",
   why="Asked only to check those few categories. Skip if you prefer not to say.",
   explain="Some categories, like Woman of the Year and Best Female Entrepreneur, are open only to women. "
           "I ask only to check those; skipping is fine and simply marks them as 'needs check'.")
_q(id="age", topic="eligibility", kind="number",
   prompt="One category is for entrepreneurs under 35. How old is {nominee}?",
   why="Asked only for the under-35 category. Skip if you prefer.",
   explain="Best Young Entrepreneur is open only to people under 35. I ask only to check that one "
           "category; skipping is fine.")

# ---- stage 1: achievements (Essay form) ----------------------------------------------------------
_q(id="D1", topic="achievements", kind="long", stage=1, depth=("number", "date", "detail"), detail_min=250,
   prompt="What has {nominee} achieved since January 1, 2025? Tell me the 2 to 4 results you're proudest of, "
          "with numbers and dates where you can.",
   explain="This is the heart of every nomination. Judges look for a few specific results since January 1, "
           "2025: what changed, by how much, and when. A few achievements told well beat a long list, and "
           "each claim is stronger with a number or a document behind it. Anything earlier counts only as "
           "background.",
   micro=["What are the 2 or 3 results since January 2025 you're proudest of?",
          "Can you put a number on each one (how much, how many, by what percentage)?",
          "Roughly when did each one happen?"],
   example="Since January 2025 the bakery opened three stores (March, June and October), and annual sales "
           "grew from $4.1M to $5.6M (+37%). Daily donations of unsold bread cut food waste by 22%, as our "
           "waste log shows. A new apprenticeship trained 14 bakers; 11 now work for us.",
   placeholder="Since January 2025 we...")
_q(id="D2", topic="achievements", kind="long", stage=1, depth=("number",),
   prompt="Now list up to 10 chief accomplishments since January 2025, one short line each.",
   explain="Judges often read this list first. One line per accomplishment, lead with the result "
           "('On-time delivery up from 92% to 97%'), and keep each line short. Up to ten; fewer strong "
           "lines are better than ten thin ones.",
   micro=["Which results would you put on a short list (up to 10)?",
          "Do any of them come with a number you can add?"],
   example="- Opened 3 stores in 2025 (March, June, October)\n- Sales up 37% to $5.6M\n"
           "- Food waste down 22% through daily donations\n- Trained 14 apprentice bakers; hired 11",
   placeholder="- one result per line")

# ---- stage 2: background and significance (Organization form) ------------------------------------
_q(id="C1", topic="story", kind="long", stage=2, depth=("detail",), detail_min=120,
   prompt="Tell me {nominee}'s story so far: when it started, what it does, and how it was doing before 2025.",
   explain="Background helps judges who don't know your field see where you started, so the recent results "
           "stand out. Keep it short and factual. Older milestones and awards belong here, not in the "
           "achievements.",
   micro=["When and how did it start?", "What does it do today, and for whom?",
          "How was it doing before 2025 (size, key milestones)?"],
   example="Founded in 2012 as a single bakery in Dayton, the company grew to six stores by 2019. Sales were "
           "flat from 2020 to 2022 while it rebuilt its supplier base.",
   placeholder="It started in...")
_q(id="E1", topic="story", kind="long", stage=2, depth=("comparison", "number"),
   prompt="Why do these achievements matter? Compare them with others in your industry, or with {nominee}'s "
          "own past performance.",
   explain="Judges want to know why a result is remarkable. A comparison makes a number meaningful: "
           "'up 31% while the sector grew 5%', or 'from 19 days to 6 days'. If you have no industry "
           "benchmark, compare with your own past. Stay modest and let the facts speak.",
   micro=["How do these results compare with your own past (before and after)?",
          "Do you know how they compare with others in your industry?",
          "What made them hard to achieve?"],
   example="Our 37% sales growth compares with about 4% for bakeries in our region (state retail association, "
           "2025). Waste fell 22% against our own target of 10%.",
   placeholder="Compared with...")

# ---- stage 3: product or service (Product/Service form) ------------------------------------------
_q(id="F1", topic="product", kind="text", stage=3, depth=("date",),
   prompt="When was {nominee} released? If it's a new version of an existing product, when did that version "
          "come out?",
   explain="Product categories are for products released, or updated, since January 1, 2025. Give the exact "
           "date if you have it, and say whether it was brand-new or a new version.",
   micro=["Is it a brand-new product or a new version of an existing one?", "On what date was it released?"],
   example="Version 2.0, a major update of our scheduling app, was released on March 3, 2025.",
   placeholder="Released on...")
_q(id="G1", topic="product", kind="long", stage=3, depth=("detail",), detail_min=200,
   prompt="What does {nominee} do? Describe its features, functions and benefits, and what's new.",
   explain="Explain it as you would to a smart outsider: the problem it solves, for whom, the main "
           "features, and the benefit users get. Mention what's new in this release.",
   micro=["What problem does it solve, and for whom?", "What are its main features?",
          "What's new in this release?"],
   example="The app lets small clinics book, remind and reschedule patients by text. Version 2.0 added "
           "two-way messaging and a waitlist that fills cancelled slots automatically.",
   placeholder="It helps...")
_q(id="G3", topic="product", kind="long", stage=3, depth=("number", "comparison"),
   prompt="How has it done in the market so far? Sales, revenue, customers or units, and how that compares "
          "with your targets or the past.",
   explain="Numbers convince judges: revenue, customers, units sold, growth, and how they compare with "
           "expectations or past performance, if you can share that.",
   micro=["How many customers or units, or how much revenue, so far?",
          "How does that compare with your target or with last year?"],
   example="Since launch, 12,400 subscriptions have been sold ($1.9M), 40% above the first-year target of 8,800.",
   placeholder="So far...")
_q(id="G4", topic="product", kind="long", stage=3, depth=("evidence",),
   prompt="How have customers and critics received it? Ratings, reviews, satisfaction scores or short "
          "testimonials (with the person's role).",
   explain="Praise from others is strong evidence. Quote short testimonials with the person's role and type "
           "of organization, and give ratings or reviews with their source.",
   micro=["Any ratings or reviews (where, and how many)?",
          "Any short customer quotes you can share, with the person's role?"],
   example="Rated 4.6 out of 5 from 950 app-store reviews. \"It saved our front desk two hours a day.\" "
           "(office manager, a dental practice)",
   placeholder="Customers say...")

# ---- evidence (optional on every form) -----------------------------------------------------------
_q(id="J2", topic="evidence", kind="long", stage=4, optional=True,
   prompt="Do you have documents that back up these claims, like reports, press releases or screenshots? "
          "Name each one and say what it shows.",
   explain="Optional, but judges trust claims they can check. For each document, say what it proves, for "
           "example 'Audited revenue summary (PDF): confirms 2025 revenue'.",
   micro=["Which documents do you have (reports, press releases, screenshots)?", "What does each one show?"],
   example="Sales report (PDF): confirms the 37% growth. Waste log summary (PNG): shows the 22% reduction.",
   placeholder="Annual report (PDF): shows...")
_q(id="J1", topic="evidence", kind="files", stage=4, optional=True,
   prompt="Would you like to add any files or links (press coverage, reports, product pages)? "
          "Add them here, or skip.",
   explain="Optional. Files and links are attached to every nomination you save, so judges can check your "
           "claims. Only add material you're happy for the judges to see.")

# Offers: yes/no steps that bend the interview to the nominee.
_q(id="offer_product", topic="product", kind="yesno",
   prompt="Do you also have a product or service you'd like to nominate?",
   explain="Product categories honor a product or service released or updated since January 1, 2025. "
           "If the organization sells one, four short questions can open those categories too.")
_q(id="offer_other", topic="story", kind="yesno",
   prompt="Would you also like to nominate {org} itself? A few questions about its achievements and story "
          "open the Essay and Organization forms.",
   explain="Essay and Organization categories honor the company's achievements since January 1, 2025, not "
           "only the product. Answering them is optional.")

MEGA_IDS = ["D1", "D2", "C1", "E1", "F1", "G1", "G3", "G4", "J2", "J1"]
STAGE_QUESTIONS = {1: ["D1", "D2"], 2: ["C1", "E1"], 3: ["F1", "G1", "G3", "G4"], 4: ["J2", "J1"]}
STAGE_FORMS = {1: [273], 2: [288], 3: [275], 4: []}
STAGE_TOPIC_TEXT = {1: "about achievements", 2: "about background and significance",
                    3: "about your product", 4: "about evidence"}


def get(qid):
    return Q[qid]


def prompt_for(qid, nominee="the nominee", org="the organization"):
    return Q[qid].prompt.replace("{nominee}", nominee or "the nominee").replace("{org}", org or "the organization")
