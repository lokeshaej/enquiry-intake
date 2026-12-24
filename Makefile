.PHONY: install test live check serve
install:  ; pip install -e ".[dev,llm,docling]"
test:     ; pytest -q
live:     ; pytest -m live -q -s
check:    ; enquiry-intake ping && enquiry-intake evaluate
serve:    ; enquiry-intake serve
