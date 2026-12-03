"""Synthetic documents with dummy identifiers only."""
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont

FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
def inc_text(name="ABC Private Limited"):
    return f"CERTIFICATE OF INCORPORATION\nMinistry of Corporate Affairs\nRegistrar of Companies, Bengaluru\nCorporate Identity Number: U12345KA2020PTC123456\nThis is to certify that {name} is this day incorporated under the Companies Act, 2013\n"
def pan_text(pan="ABCDE1234F", name="ABC PRIVATE LIMITED"):
    return f"INCOME TAX DEPARTMENT\nPermanent Account Number\nPAN: {pan}\nName: {name}\n"
def gst_text(gstin="29ABCDE1234F1Z5", name="ABC PRIVATE LIMITED"):
    return f"Government of India\nGoods and Services Tax\nRegistration Certificate\nGSTIN: {gstin}\nLegal Name: {name}\n"
def bank_text(holder="ABC Private Limited", acct="123456789012", ifsc="HDFC0001234"):
    return f"CANCELLED CHEQUE\nHDFC Bank Branch Bengaluru\nAccount Holder Name: {holder}\nA/C No: {acct}\nIFSC: {ifsc}\n"

FORM = dict(company_name="ABC Pvt Ltd", contact_email="accounts@abc.example", registered_state="Karnataka", pan="ABCDE1234F",
            gstin="29ABCDE1234F1Z5", bank_name="HDFC Bank", account_holder="ABC Private Limited", account_number="123456789012", ifsc="HDFC0001234")

def doc(text, status="ok", confidence=None, message=""):
    return {"text": text, "status": status, "confidence": confidence, "message": message}
def good_docs(**kw):
    return {"incorporation": doc(inc_text()), "pan": doc(pan_text()), "gst": doc(gst_text()), "bank": doc(bank_text()), **kw}

def render_image(lines, path, size=(1500, 600), rotate=0, width=None):
    im = Image.new("RGB", size, "white"); d = ImageDraw.Draw(im); f = ImageFont.truetype(FONT, 34)
    for i, l in enumerate(lines): d.text((60, 50 + i * 70), l, font=f, fill="black")
    if rotate: im = im.rotate(rotate, expand=True)
    if width: im = im.resize((width, int(im.height * width / im.width)))
    im.save(path); return Path(path)

def text_pdf(pages, path, encrypt=None):
    from reportlab.pdfgen import canvas
    c = canvas.Canvas(str(path), encrypt=encrypt)
    for lines in pages:
        y = 800
        for l in lines: c.drawString(60, y, l); y -= 24
        c.showPage()
    c.save(); return Path(path)

def scanned_pdf(image_paths, path):
    ims = [Image.open(p).convert("RGB") for p in image_paths]
    ims[0].save(path, save_all=True, append_images=ims[1:]); return Path(path)
