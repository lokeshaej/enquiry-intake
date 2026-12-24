"""The data shapes. These pydantic classes are ALSO the strict JSON schemas given to the models (tool calling),
so the model cannot return a field we do not know. Every value is a Candidate with the exact quote it came from."""
from typing import Literal, Optional

from pydantic import BaseModel, Field, create_model

Label = Literal["QUOTATION_ENQUIRY", "CLARIFICATION_REPLY", "PURCHASE_ORDER", "ARTWORK_OR_PROOF", "INVOICE_OR_PAYMENT", "COMPLAINT", "NOT_BUSINESS"]


class Status:                       # enquiry status model from the spec
    RECEIVED = "RECEIVED"
    NOT_ENQUIRY = "NOT_ENQUIRY"
    EXTRACTED = "EXTRACTED"
    NEEDS_REVIEW = "NEEDS_REVIEW"
    AWAITING_CUSTOMER = "AWAITING_CUSTOMER"
    READY = "READY"
    DUPLICATE = "DUPLICATE"
    CLOSED_NO_RESPONSE = "CLOSED_NO_RESPONSE"
    OPEN = (EXTRACTED, NEEDS_REVIEW, AWAITING_CUSTOMER, READY)


class Candidate(BaseModel):
    """One value the customer gave, with proof."""
    value: str = Field(description="The value as written, for example 250, 30k, 1 lakh, white kraft.")
    unit: Optional[str] = Field(None, description="Unit as written (mm, cm, inch). Leave out if the text gives none.")
    quote: str = Field(description="The exact words copied from the text that contain this value.")
    source: str = Field("mail body", description="File name the quote comes from, or 'mail body'.")
    confidence: float = Field(0.9, description="0 to 1. Lower if unclear, handwritten, or marked with question marks.")


# field name -> description given to the model
FIELD_DESC = {
    "length": "Bag length = bag height (the L or H dimension). Fill it from a labelled size: in a 'W x G x L' or 'W x G x H' header the THIRD number is the length; also 'length 320', 'height 320'. Also '330 mm tall', '330 high', 'height 330': a number described as tall or high is the length.",
    "width": "Face width of the bag (the W dimension). In a 'W x G x L' header the FIRST number.",
    "side_gusset": "Gusset explicitly called a SIDE gusset.",
    "bottom_gusset": "Gusset explicitly called a BOTTOM gusset (bottom depth).",
    "gusset_unlabelled": "A gusset size whose kind (side or bottom) is not stated, for example 'G 120', 'gusset 100', or the G number of a 'W x G x L' header (the SECOND number).",
    "flap": "Flap size.",
    "top_fold": "Top fold size.",
    "gsm": "Paper weight in GSM (per layer if several). Give BOTH candidates if two places disagree.",
    "paper": "Paper type or colour, for example brown kraft, white kraft, food grade, FSC.",
    "print_colours": "Number of print colours as a whole number. 0 if plain or no print.",
    "ink_names": "Each named ink (Pantone or process name) as a separate candidate.",
    "print_coverage_pct": "Printed area percent of the bag (10, 20, 30 ... 100).",
    "print_sides": "Number of printed sides. 'front and back' or 'both sides' = 2.",
    "varnish": "Gloss, Matte or None.",
    "features": "Each extra feature as a separate candidate (tear tape, window, U notch, glue strip ...).",
    "handle_type": "twisted, flat, rope, Dcut or none.",
    "handle_size": "Handle width or size.",
    "layers": "Layer construction (corrugated, foil, laminated, 3-ply ...).",
    "window": "Window and its size if mentioned.",
    "quantities": "Order quantity tiers for THIS size, one candidate per tier, value as written (30k, 1 lakh, 1,00,000).",
    "order_unit": "For printed rolls only: pieces, metres or kg.",
    "packing_mode": "carton or bundle.",
    "pack_size": "Pieces per carton or per bundle.",
    "pallet": "Pallet type and limits (Euro, UK, max height, straps, stretch film).",
    "delivery_date": "Requested delivery date.",
    "delivery_place": "Delivery place.",
    "target_price": "Target price if the customer states one.",
    "customer_ref": "Customer's own RFQ or reference number.",
    "size_unlabelled": "Use ONLY when the order of a size such as '250 x 100 x 320' is NOT labelled anywhere (no W/G/L or width/length header). If a header like 'W x G x L' names the order, leave this empty and fill width, gusset_unlabelled and length instead.",
    "bag_type_phrase": "The customer's words for the bag, translated to English if needed (e.g. 'V-bottom with flap').",
}
FIELDS = list(FIELD_DESC)

RawItem = create_model("RawItem", **{f: (list[Candidate], Field(default_factory=list, description=d)) for f, d in FIELD_DESC.items()})


class Customer(BaseModel):
    company: Optional[str] = None
    contact_name: Optional[str] = None
    email: Optional[str] = None
    phone: Optional[str] = None


class Extraction(BaseModel):
    customer: Customer = Customer()
    items: list[RawItem] = Field(default_factory=list, description="One item per bag SIZE. Quantity tiers go inside the item.")  # type: ignore[valid-type]


class Classification(BaseModel):
    label: Label
    confidence: float = Field(description="0 to 1")
    reason: str = Field(description="One line")


class BagTypeProposal(BaseModel):
    bag_type_id: Optional[int] = Field(None, description="1 to 17, or null if it cannot be decided")
    confidence: float
    reasoning: str = Field(description="Which steps you followed: gussets, then flap and handles, then layers")


class ReplyAnswer(BaseModel):
    item: Optional[int] = Field(None, description="Item number the answer is for; null if it applies to all items")
    field: str
    value: str
    unit: Optional[str] = None
    quote: str = Field(description="Exact words from the customer reply")
    confidence: float = 0.9


class ReplyMapping(BaseModel):
    answers: list[ReplyAnswer] = Field(default_factory=list)


class TextOut(BaseModel):
    text: str
