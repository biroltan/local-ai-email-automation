# Implementation API

`parse_message(raw: bytes) -> dict` validates MIME size, headers and body. Attachments mark the message incomplete.

`validate_proposal(proposal, message) -> dict` accepts exactly `role`, `intent`, `quote`; labels are bounded enumerations and the quote must occur in the source subject/body. It validates the contract, not the semantic correctness of a model prediction.

`ReviewStore(connection=None)` uses an in-memory SQLite database by default. `submit(message, proposal, draft)` returns `(input_hash, created)`. A duplicate message does not create another job. `edit(key, draft)` invalidates approval. `approve(key, reviewer)` binds the review to the current content. `export(key)` returns MIME bytes; it never sends them.

Draft validation compares the exact multiset of numeric tokens and links with the original body. This is a conservative preservation check, not translation or semantic validation. A reviewer label is local metadata and is not authenticated.
