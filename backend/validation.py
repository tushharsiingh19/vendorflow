"""Rule-based validation + decision engine (India: PAN, GSTIN, IFSC). No external deps."""
import re, difflib

STATES = {"01":"Jammu and Kashmir","02":"Himachal Pradesh","03":"Punjab","04":"Chandigarh","05":"Uttarakhand","06":"Haryana","07":"Delhi","08":"Rajasthan","09":"Uttar Pradesh","10":"Bihar","11":"Sikkim","12":"Arunachal Pradesh","13":"Nagaland","14":"Manipur","15":"Mizoram","16":"Tripura","17":"Meghalaya","18":"Assam","19":"West Bengal","20":"Jharkhand","21":"Odisha","22":"Chhattisgarh","23":"Madhya Pradesh","24":"Gujarat","26":"Dadra and Nagar Haveli and Daman and Diu","27":"Maharashtra","29":"Karnataka","30":"Goa","31":"Lakshadweep","32":"Kerala","33":"Tamil Nadu","34":"Puducherry","35":"Andaman and Nicobar Islands","36":"Telangana","37":"Andhra Pradesh","38":"Ladakh"}
DOC_TYPES = {"incorporation": "Certificate of Incorporation", "pan": "PAN Card", "gst": "GST Certificate", "bank": "Cancelled Cheque / Bank Proof"}
REQUIRED = {"company_name":"Company name","contact_email":"Contact email","registered_state":"Registered state","pan":"PAN","gstin":"GSTIN","bank_name":"Bank name","account_holder":"Account holder name","account_number":"Account number","ifsc":"IFSC"}
PAN_RE, GSTIN_RE, IFSC_RE = r"[A-Z]{5}[0-9]{4}[A-Z]", r"\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z]", r"[A-Z]{4}0[A-Z0-9]{6}"
EMAIL_RE = r"[^@\s]+@[^@\s]+\.[^@\s]+"
SUFFIX = {"pvt": "private", "ltd": "limited", "co": "company", "corp": "corporation"}
LEGAL = {"private", "limited", "llp", "company", "corporation", "inc", "and", "m", "s", "ms"}
MIN_OCR_CONF = 60        # name mismatches from OCR below this confidence are never treated as strong evidence

# ---- document classification: weighted indicators, several per type ----
INDICATORS = {
    "incorporation": [("certificate of incorporation", 3), ("corporate identity number", 2), ("registrar of companies", 2),
                      ("ministry of corporate affairs", 2), ("companies act", 1), ("incorporated", 1)],
    "pan": [("permanent account number", 3), ("income tax department", 3), (r"\b[A-Z]{5}\d{4}[A-Z]\b", 1), ("govt. of india", 1)],
    "gst": [("goods and services tax", 3), ("gstin", 2), ("registration certificate", 1), ("form gst reg", 3), ("legal name", 1), ("trade name", 1), (r"\b\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z]\b", 2)],
    "bank": [("cancelled", 2), ("cheque", 2), ("ifsc", 2), ("account holder", 1), ("account no", 1), ("a/c", 1), ("bank", 1), ("branch", 1), ("passbook", 1), ("bank statement", 1)],
}

def classify(text: str):
    """Returns (type|None, label, scores). label: 'confident' | 'uncertain' | 'unknown'."""
    flat = re.sub(r"\s+", " ", text)
    low = flat.lower()
    scores = {}
    for t, inds in INDICATORS.items():
        sc = 0
        for pat, w in inds:
            hit = re.search(pat, flat) if pat.startswith(("\\b", "[")) else pat in low
            sc += w if hit else 0
        scores[t] = sc
    ranked = sorted(scores.items(), key=lambda kv: -kv[1])
    (t1, s1), (_, s2) = ranked[0], ranked[1]
    if s1 == 0: return None, "unknown", scores
    if s1 >= 3 and s1 - s2 >= 2: return t1, "confident", scores
    return t1, "uncertain", scores

def norm(n: str) -> str:
    n = re.sub(r"[^a-z0-9 ]", " ", (n or "").lower().replace("&", " and "))
    return " ".join(SUFFIX.get(t, t) for t in n.split())

def core(n: str) -> str:
    t = [w for w in norm(n).split() if w not in LEGAL]
    return " ".join(t) or norm(n)

def sim(a: str, b: str) -> float:
    a, b = core(a), core(b)
    return difflib.SequenceMatcher(None, a, b).ratio() if a and b else 0.0

def compact(text: str) -> str:
    """Upper-case, whitespace removed: lets identifiers match even when OCR inserts spaces."""
    return re.sub(r"\s+", "", text.upper())

def labelled(text: str, labels: str):
    m = re.search(rf"(?:{labels})[ \t]*[:\-]?[ \t]*([^\n]+)", text, re.I)
    return re.sub(r"^(m/s\.?|messrs\.?)\s+", "", m.group(1).strip(" .:-|"), flags=re.I) if m and m.group(1).strip(" .:-|") else None

def company_name_in(doc_type: str, text: str):
    if doc_type == "incorporation":
        m = re.search(r"certify\s+that\s+(.+?)\s+is\s+(?:this\s+day\s+)?incorporated", text, re.I | re.S)
        if m: return re.sub(r"\s+", " ", m.group(1)).strip()
        return labelled(text, r"company name|name of (?:the )?company")
    if doc_type == "gst": return labelled(text, r"legal name(?: of business)?|trade name|company name")
    if doc_type == "pan": return labelled(text, r"company name|name of (?:the )?(?:entity|company)|name")

def validate(f: dict, docs: dict) -> list:
    """f: form fields. docs: {type: {"text","status","confidence","message"}} (status from extract.Extraction.status).
    Returns [{check,status,message}] with status pass|warn|fail|critical."""
    R = []
    add = lambda c, s, m: R.append({"check": c, "status": s, "message": m})
    f = {k: str(f.get(k) or "").strip() for k in REQUIRED}
    pan, gstin, ifsc = f["pan"].upper(), f["gstin"].upper(), f["ifsc"].upper()

    # 1. Completeness
    missing = [l for k, l in REQUIRED.items() if not f[k]]
    for l in missing: add("Completeness", "fail", f"{l} is missing. Please fill it in.")
    if not missing: add("Completeness", "pass", "All required fields are filled.")
    if f["contact_email"] and not re.fullmatch(EMAIL_RE, f["contact_email"]):
        add("Email format", "fail", "Contact email does not look valid. Please check it.")
    if f["registered_state"] and norm(f["registered_state"]) not in {norm(s) for s in STATES.values()}:
        add("Registered state", "fail", "Registered state is not a recognised Indian state or union territory. Please choose from the list.")

    # 2. Documents: present, readable, correct type
    usable = {}     # type -> doc, only when text was read and the type is confirmed
    for t, label in DOC_TYPES.items():
        d, chk = docs.get(t), "Document: " + label
        if not d:
            add(chk, "fail", f"{label} has not been uploaded. Please upload it."); continue
        st = d.get("status", "ok")
        if st != "ok":
            add(chk, "warn", (d.get("message") or "The document could not be read.") + " It has not been rejected; it needs manual review or a clearer upload."); continue
        kind, label_c, _ = classify(d["text"])
        if label_c == "confident" and kind == t:
            add(chk, "pass", f"{label} read and recognised."); usable[t] = d
        elif label_c == "confident":
            add(chk, "fail", f"The file uploaded as {label} looks like a {DOC_TYPES[kind]}. Please upload the correct document.")
        else:
            add(chk, "warn", f"The {label} could not be confidently identified from its text. It needs manual review or a clearer upload.")
            usable[t] = d if label_c == "uncertain" and kind == t else None
            if usable[t] is None: del usable[t]

    # 3. Formats
    if f["pan"]:
        ok = re.fullmatch(PAN_RE, pan)
        add("PAN format", "pass" if ok else "fail", "PAN format is valid." if ok else "PAN must be 5 letters, 4 digits, 1 letter (e.g. ABCDE1234F).")
    gst_ok = bool(f["gstin"]) and re.fullmatch(GSTIN_RE, gstin)
    if f["gstin"]:
        add("GSTIN format", "pass" if gst_ok else "fail", "GSTIN format is valid." if gst_ok else "GSTIN must be 15 characters (e.g. 29ABCDE1234F1Z5).")
    if gst_ok and re.fullmatch(PAN_RE, pan):
        same = gstin[2:12] == pan
        add("GSTIN vs PAN", "pass" if same else "fail", "The PAN embedded in the GSTIN matches the declared PAN." if same else "The PAN embedded in the GSTIN does not match the declared PAN. Correct whichever is wrong.")
    if gst_ok:
        st = STATES.get(gstin[:2])
        if not st: add("GSTIN state code", "fail", f"GSTIN state code {gstin[:2]} is not a valid GST state code.")
        elif not f["registered_state"]: add("GSTIN state code", "warn", "Cannot compare the GSTIN state code because the registered state is missing.")
        elif norm(st) != norm(f["registered_state"]):
            add("GSTIN state code", "warn", f"GSTIN state code {gstin[:2]} indicates {st}, but the declared state is {f['registered_state']}. Confirm which is correct.")
        else: add("GSTIN state code", "pass", "GSTIN state code matches the declared state.")
    if f["ifsc"]:
        ok = re.fullmatch(IFSC_RE, ifsc)
        add("IFSC format", "pass" if ok else "fail", "IFSC format is valid." if ok else "IFSC must be 4 letters, a 0, then 6 letters or digits (e.g. HDFC0001234).")
    if f["account_number"]:
        ok = re.fullmatch(r"\d{9,18}", f["account_number"])
        add("Account number format", "pass" if ok else "fail", "Account number format is valid." if ok else "Account number must be 9 to 18 digits.")

    # 4. Company name across incorporation and GST documents (the PAN card is handled separately below)
    names = {}
    for t in ("incorporation", "gst"):
        d = usable.get(t)
        if not d or not f["company_name"]: continue
        label = "Company name vs " + DOC_TYPES[t]
        found = company_name_in(t, d["text"])
        conf = d.get("confidence")
        reliable = conf is None or conf >= MIN_OCR_CONF
        if not found:
            if core(f["company_name"]) in norm(d["text"]): add(label, "pass", "Company name found in the document.")
            else: add(label, "warn", "Could not locate a company name in the document. It needs manual review or a clearer upload.")
            continue
        s = sim(f["company_name"], found)
        if s >= 0.85: add(label, "pass", "Company name matches (legal suffixes such as Pvt Ltd / Private Limited are ignored).")
        elif s >= 0.6: add(label, "warn", f"The company name on the {DOC_TYPES[t]} is similar to, but not the same as, the declared name. Please confirm the exact legal name.")
        elif not reliable: add(label, "warn", f"The company name on the {DOC_TYPES[t]} differs, but the scan quality is low, so this is not conclusive. Please upload a clearer copy.")
        else:
            add(label, "fail", f"The company name on the {DOC_TYPES[t]} differs from the declared company name. Please check you uploaded the right document.")
            names[t] = found
    if len(names) == 2:   # corroborated: both documents mismatch AND agree with each other
        if sim(names["incorporation"], names["gst"]) >= 0.8:
            add("Identity mismatch", "critical", "Both the Certificate of Incorporation and the GST Certificate consistently name a different company than the one declared.")
        else:
            add("Identity mismatch", "warn", "The incorporation and GST documents disagree with the declared name and with each other. Manual review is needed.")

    d = usable.get("pan")
    if d and re.fullmatch(PAN_RE, pan):
        comp = compact(d["text"])
        if pan in comp: add("PAN vs PAN Card", "pass", "The declared PAN appears on the PAN card.")
        elif re.search(PAN_RE, re.sub(r"[^A-Z0-9]+", " ", d["text"].upper())):
            add("PAN vs PAN Card", "fail", "The PAN on the card does not match the declared PAN (or the scan is unclear). Check the PAN and upload a clearer copy if needed.")
        else: add("PAN vs PAN Card", "warn", "No PAN could be read from the card. It needs manual review or a clearer upload.")
        if pan[3] == "P":
            add("PAN card name", "pass", "PAN belongs to an individual (e.g. a proprietor); the personal name is not compared with the business name.")
        elif f["company_name"]:
            found = company_name_in("pan", d["text"])
            s = sim(f["company_name"], found) if found else 0
            add("PAN card name", "pass" if s >= 0.85 else "warn", "Entity name on the PAN card matches." if s >= 0.85 else "The entity name on the PAN card could not be matched to the company name. Manual review is needed.")
    d = usable.get("gst")
    if d and gst_ok:
        comp = compact(d["text"])
        if gstin in comp: add("GSTIN vs GST Certificate", "pass", "The declared GSTIN appears on the GST certificate.")
        elif re.search(GSTIN_RE, re.sub(r"[^A-Z0-9]+", " ", d["text"].upper())):
            add("GSTIN vs GST Certificate", "fail", "The GSTIN on the certificate does not match the declared GSTIN (or the scan is unclear). Check it and upload a clearer copy if needed.")
        else: add("GSTIN vs GST Certificate", "warn", "No GSTIN could be read from the certificate. It needs manual review or a clearer upload.")

    # 5. Bank
    if f["account_holder"] and f["company_name"]:
        if sim(f["account_holder"], f["company_name"]) >= 0.85: add("Account holder vs company", "pass", "Account holder name matches the company name.")
        else: add("Account holder vs company", "warn", "The account holder name differs from the company name. Please explain the relationship or provide an account in the company's name.")
    d = usable.get("bank")
    if d:
        comp, holder = compact(d["text"]), labelled(d["text"], r"account holder(?: name)?|a/c name|account name|beneficiary name")
        if holder and f["account_holder"]:
            ok = sim(f["account_holder"], holder) >= 0.85
            add("Account holder vs bank proof", "pass" if ok else "warn", "Bank proof shows the declared account holder." if ok else "The account holder on the bank proof differs from the declared account holder. Please correct one of them.")
        elif f["account_holder"]:
            ok = core(f["account_holder"]) in norm(d["text"])
            add("Account holder vs bank proof", "pass" if ok else "warn", "Declared account holder found on the bank proof." if ok else "Could not find the account holder name on the bank proof. It needs manual review or a clearer upload.")
        ok = bool(f["account_number"]) and f["account_number"] in comp
        add("Account number vs bank proof", "pass" if ok else "warn", "Declared account number found on the bank proof." if ok else "The declared account number was not found on the bank proof. Check it or upload a clearer proof.")
        ok = bool(ifsc) and ifsc in comp
        add("IFSC vs bank proof", "pass" if ok else "warn", "Declared IFSC found on the bank proof." if ok else "The declared IFSC was not found on the bank proof. Check it or upload a clearer proof.")
    return R

def decide(results: list):
    """Rejected only for corroborated critical issues; any other non-pass -> Pending; else Approved."""
    bad = [r for r in results if r["status"] != "pass"]
    crit = [r for r in bad if r["status"] == "critical"]
    if crit: status = "Rejected"
    elif bad: status = "Pending"
    else: status = "Approved"
    reasons = [r["message"] for r in (crit + [r for r in bad if r["status"] != "critical"])] or \
        ["All required information and documents are present, readable and consistent. (Checks are automated; no external government or bank verification was performed.)"]
    return status, reasons
