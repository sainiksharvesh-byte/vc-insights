"""Cleaning the news before it is shown or counted. Rules, no model; applied at site-build time, so every
improvement here re-cleans all stored headlines.

1. One story, many outlets: headlines within 3 days whose words overlap by 40%+ (Jaccard, common words
   left out) are one story. Headlines from the same outlet are never merged (template pages such as
   "X Market Size, Share..." differ only in the product). The earliest headline represents the story;
   the others are listed as "also reported by".
2. India or global: a headline counts as Indian if it names India, an Indian place, rupees / crore / lakh,
   an Indian regulator or market term, or comes from a known Indian outlet. Others are "global or unclear":
   kept out of players, deals, entrants and summaries, and listed separately.
3. Market-research press releases ("Shampoo Market Size, Share & Trends [2034]") from report sellers are
   flagged: shown only under Market size, never as news.
4. Wrong product: "pet shampoo" is not shampoo, "car perfume" is not perfume, Acne Studios is not acne care.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta

INDIA_WORDS = re.compile(
    r"\b(India|Indian|Indians|Bharat|Hindustan|Delhi|Mumbai|Bombay|Bengaluru|Bangalore|Chennai|Kolkata|Hyderabad|Pune|"
    r"Ahmedabad|Jaipur|Lucknow|Chandigarh|Kochi|Indore|Surat|Nagpur|Kerala|Gujarat|Punjab|Maharashtra|Karnataka|"
    r"Tamil Nadu|Telangana|Andhra|Bihar|Odisha|Assam|Goa|Rajasthan|Uttar Pradesh|Madhya Pradesh|West Bengal|Haryana|"
    r"Noida|Gurugram|Gurgaon|NCR|crore|crores|lakh|lakhs|Rs\.?|INR|Diwali|Holi|Navratri|Onam|Pongal|Durga Puja|"
    r"Raksha Bandhan|Ayurved\w*|FSSAI|SEBI|RBI|IRDAI|NPCI|UPI|GST|CDSCO|BIS|Sensex|Nifty|BSE|NSE|DRHP|kirana|desi|"
    r"Tier[- ]?(?:2|II|3|III)|Bollywood|IPL|Shark Tank India|Flipkart|Nykaa|Zepto|Blinkit|Swiggy|Zomato|Meesho|"
    r"Myntra|Reliance|Tata|Mahindra|Adani|Dabur|Marico|Emami|HUL|Hindustan Unilever|ITC|Godrej|GCPL|Britannia|"
    r"Nestle India|Amul|Patanjali|Mamaearth|Honasa|boAt|Lenskart|Paytm|PhonePe|Razorpay|Zerodha|Groww)\b|₹")

INDIAN_SOURCES = re.compile(
    r"India|Indian|Desi|Bharat|Hindu|Times of India|Economic Times|\bET\b|Mint|Moneycontrol|YourStory|Inc42|Entrackr|"
    r"Adgully|afaqs|Storyboard18|ThePrint|TheWire|Wire\.in|NDTV|News18|ANI|PTI|IANS|Business Standard|BusinessLine|"
    r"Deccan|Tribune|Telegraph India|Hindustan|Financial Express|Outlook|Firstpost|Scroll|Quint|Republic|Zee|Aaj Tak|"
    r"Lokmat|Mathrubhumi|Manorama|Sakal|Dainik|Jagran|Amar Ujala|Bhaskar|Free Press|Mid-?day|DNA|Exchange4Media|"
    r"MediaNews4U|MediaBrief|CNBC TV18|CNBC-TV18|Kotak|Zerodha|Groww|Univest|Fibre2Fashion|Apparel Resources|IFAB|"
    r"Curly Tales|Homegrown|Better India|Indiatimes|Femina|Grazia India|Vogue India|ELLE India|GQ India|Forbes India|"
    r"Fortune India|Entrepreneur India|Business Today|India Today|pib\.gov\.in|\.in\b|Medianama|Trak\.in|Retail4growth|"
    r"FoodTechBiz|Hotelier India|IMPACT|MarkHub24|Passionate In Marketing|BW |Businessworld|Moneylife|Swarajya|OpIndia|"
    r"Siasat|Sentinel Assam|Kashmir|Navbharat|Cinema Express|Filmfare|Pinkvilla|Koimoi|Tellychakkar|Telly|BMI|VCCircle|"
    r"Healthshots|MensXP|Herzindagi|ABP|Social Samosa|scanx|Open Magazine|IndulgExpress|CarAndBike|FoneArena|"
    r"MySmartPrice|Crypto Times|Inshorts|Dairynews|Telangana Today|Hans India|Dailyhunt|OnManorama|Gadgets ?360|"
    r"91mobiles|Autocar India|Rushlane|Gaadiwaadi|Indian Retailer|India Retailing|Storyboard|Asian Age|Pioneer|"
    r"Statesman|Assam Tribune|Northeast|Kalinga|Odisha|Patrika|Prabhat|Lokstej|Navjivan|Jansatta|LatestLY|Mojo|"
    r"StartupTalky|Indian Startup|Brand Equity|Kalinga TV|Republicworld",
    re.I)

REPORT_SOURCES = re.compile(
    r"Fortune Business Insights|Grand View Research|Fact\.?MR|IMARC|Market\.us|IndexBox|Future Market Insights|"
    r"Mordor|MarketsandMarkets|Precedence Research|Allied Market|Research and Markets|ResearchAndMarkets|Expert Market|"
    r"Business Research Insights|Market Research Future|Cognitive Market|Verified Market|Data Bridge|Tridge|"
    r"Observatory of Economic Complexity|Spherical Insights|Coherent Market|Polaris|Straits Research|6Wresearch|Ken Research|"
    r"Persistence Market|Transparency Market|Astute Analytica|SkyQuest|Zion Market|Custom Market Insights|Global Market Insights|"
    r"Market Data Forecast|Credence Research|Introspective|The Brainy Insights|Intel Market|Vantage Market|Emergen", re.I)
REPORT_TITLE = re.compile(r"\bmarket\b.{0,40}\b(size|share|forecast|outlook|report|analysis)\b|\[20\d\d\]|20\d\d-20\d\d|"
                          r"\bCAGR\b.{0,30}\b20\d\d|global industry analysis", re.I)

PET_WORDS = re.compile(r"\b(pet|pets|dog|dogs|cat|cats|puppy|puppies|kitten|kittens|canine|feline)\b", re.I)
NAMESAKES = re.compile(r"\bAcne Studios\b", re.I)          # brands named like a product of another industry
VEHICLE_SCENT = re.compile(r"\bcar\s+(shampoo|perfume|freshener|air freshener|wash|polish|wax|care)", re.I)

STOP = set("a an the of in on to for and or with by at from as is are was be its it this that new india indian india's "
           "how why what after over into amid says said will can up out".split())


def tokens(title: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9₹$]+(?:\.[0-9]+)?", title.lower().replace("’", "'"))
            if w not in STOP and len(w) > 1}


def is_report(a: dict) -> bool:
    return bool(REPORT_SOURCES.search(a.get("source", ""))) or (
        a.get("event") == "market" and bool(REPORT_TITLE.search(a["title"])) and not INDIAN_SOURCES.search(a.get("source", "")))


def is_india(a: dict) -> bool:
    return bool(INDIA_WORDS.search(a["title"]) or INDIAN_SOURCES.search(a.get("source", "")))


def wrong_topic(title: str, topic: dict) -> bool:
    """True when the headline is about a different product that shares the word (pet shampoo, car perfume)."""
    if topic.get("industry") != "pet_care" and PET_WORDS.search(title):
        return True
    if topic.get("industry") != "fashion_apparel" and NAMESAKES.search(title):
        return True
    return topic.get("industry") != "mobility" and bool(VEHICLE_SCENT.search(title))


def stories(articles: list[dict], threshold: float = 0.4, window_days: int = 3) -> dict[str, list[str]]:
    """{representative id: [ids of the same story, representative first]}."""
    reps: list[tuple[str, datetime, set, str]] = []
    groups: dict[str, list[str]] = {}
    for a in sorted(articles, key=lambda a: (a["published"], a["id"])):
        d, ts, src = datetime.fromisoformat(a["published"]), tokens(a["title"]), a.get("source", "")
        best = None
        for rid, rd, rts, rsrc in reversed(reps):
            if d - rd > timedelta(days=window_days):
                break
            if rsrc == src or not ts:
                continue
            j = len(ts & rts) / len(ts | rts)
            if j >= threshold and (best is None or j > best[0]):
                best = (j, rid)
        if best:
            groups[best[1]].append(a["id"])
        else:
            reps.append((a["id"], d, ts, src))
            groups[a["id"]] = [a["id"]]
    return groups
