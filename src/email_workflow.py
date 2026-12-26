"""Offline, evidence-bound email review. No network transports are implemented."""
from __future__ import annotations

from collections import Counter
from email import policy
from email.message import EmailMessage
from email.parser import BytesParser
from email.utils import parseaddr
import hashlib
from html.parser import HTMLParser
import json
import re
import sqlite3


class ValidationError(ValueError):
    pass


class TextOnly(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.hidden = 0

    def handle_starttag(self, tag, attrs):
        if tag in {'script', 'style'}:
            self.hidden += 1
        if tag in {'p', 'br', 'div'} and not self.hidden:
            self.parts.append('\n')

    def handle_endtag(self, tag):
        if tag in {'script', 'style'} and self.hidden:
            self.hidden -= 1

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


def address(value: str) -> str:
    if not isinstance(value, str) or '\r' in value or '\n' in value:
        raise ValidationError('Invalid email header')
    candidate = parseaddr(value)[1]
    if not re.fullmatch(r'[A-Za-z0-9.!#$%&\x27*+/=?^_`{|}~-]{1,64}@[A-Za-z0-9.-]{1,128}\.[A-Za-z]{2,16}', candidate):
        raise ValidationError('Expected one email address')
    if ',' in value or ';' in value:
        raise ValidationError('Multiple addresses are not supported')
    return candidate


def fingerprint(value) -> str:
    raw = json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode()
    return hashlib.sha256(raw).hexdigest()


def parse_message(raw: bytes) -> dict:
    if not isinstance(raw, bytes) or len(raw) > 262144:
        raise ValidationError('Message size limit is 256 KiB')
    msg = BytesParser(policy=policy.default).parsebytes(raw)
    parts = list(msg.walk())
    if len(parts) > 50:
        raise ValidationError('Too many MIME parts')
    plain, html = [], []
    incomplete = bool(msg.defects)
    for part in parts:
        incomplete = incomplete or bool(part.defects)
        if part.is_multipart():
            continue
        if part.get_content_disposition() == 'attachment':
            incomplete = True
            continue
        content_type = part.get_content_type()
        if content_type not in {'text/plain', 'text/html'}:
            incomplete = True
            continue
        try:
            content = part.get_content()
        except (LookupError, UnicodeError, ValueError):
            incomplete = True
            continue
        if content_type == 'text/plain':
            plain.append(content)
        else:
            parser = TextOnly()
            parser.feed(content)
            html.append(''.join(parser.parts))
    body = '\n'.join(plain or html).strip()
    if not body or len(body) > 32000:
        raise ValidationError('Body must contain 1 to 32000 characters')
    if any(len(msg.get_all(name, [])) != 1 for name in ('From', 'To', 'Subject')):
        raise ValidationError('Exactly one From, To and Subject header is required')
    subject = str(msg['Subject'])
    if len(subject) > 500 or '\r' in subject or '\n' in subject:
        raise ValidationError('Invalid subject')
    message = {'sender': address(str(msg['From'])), 'recipient': address(str(msg['To'])),
               'subject': subject, 'body': body, 'incomplete': incomplete}
    message['input_hash'] = fingerprint(message)
    return message


def validate_proposal(proposal: dict, message: dict) -> dict:
    expected_fields = {'sender', 'recipient', 'subject', 'body', 'incomplete', 'input_hash'}
    if not isinstance(message, dict) or set(message) != expected_fields or message['input_hash'] != fingerprint({k:v for k,v in message.items() if k != 'input_hash'}):
        raise ValidationError('Message changed after parsing')
    if not isinstance(proposal, dict) or set(proposal) != {'role', 'intent', 'quote'}:
        raise ValidationError('Unexpected proposal schema')
    if not isinstance(proposal['role'], str) or proposal['role'] not in {'customer', 'supplier', 'other'}:
        raise ValidationError('Unknown role')
    if not isinstance(proposal['intent'], str) or proposal['intent'] not in {'request_quote', 'order_update', 'other'}:
        raise ValidationError('Unknown intent')
    quote = proposal['quote']
    if not isinstance(quote, str) or not quote.strip() or len(quote) > 1000:
        raise ValidationError('A bounded evidence quote is required')
    if quote not in message['body'] and quote not in message['subject']:
        raise ValidationError('Evidence is absent from this message')
    if message['incomplete']:
        raise ValidationError('Incomplete messages require manual review')
    return {**proposal, 'input_hash': message['input_hash']}


def protected_values(text: str):
    numbers = Counter(re.findall(r'(?<!\w)\d+(?:[.,]\d+)*(?!\w)', text))
    links = Counter(x.rstrip('.,;)') for x in re.findall(r'https?://[^\s<>]+', text))
    return numbers, links


def validate_draft(source: str, draft: str) -> str:
    if not isinstance(draft, str) or not draft.strip() or len(draft) > 32000:
        raise ValidationError('Invalid draft size')
    if protected_values(source) != protected_values(draft):
        raise ValidationError('Numbers or links changed; review is required')
    return draft.strip()


class ReviewStore:
    """SQLite review store. A local workflow, not an authenticated approval service."""
    def __init__(self, connection: sqlite3.Connection | None = None):
        self.db = connection if connection is not None else sqlite3.connect(':memory:')
        self.db.row_factory = sqlite3.Row
        self.db.execute('''CREATE TABLE IF NOT EXISTS reviews (
            input_hash TEXT PRIMARY KEY, message TEXT NOT NULL, proposal TEXT NOT NULL,
            draft TEXT NOT NULL, state TEXT NOT NULL CHECK(state IN ('pending','approved','exported')),
            approval_hash TEXT, reviewer TEXT)''')

    def submit(self, message: dict, proposal: dict, draft: str) -> tuple[str, bool]:
        proposal = validate_proposal(proposal, message)
        draft = validate_draft(message['body'], draft)
        with self.db:
            cursor = self.db.execute('INSERT OR IGNORE INTO reviews VALUES(?,?,?,?,?,?,?)',
                (message['input_hash'], json.dumps(message), json.dumps(proposal), draft, 'pending', None, None))
        return message['input_hash'], cursor.rowcount == 1

    def get(self, key: str) -> dict:
        row = self.db.execute('SELECT * FROM reviews WHERE input_hash=?', (key,)).fetchone()
        if row is None:
            raise ValidationError('Unknown review')
        return dict(row)

    @staticmethod
    def approval_payload(row: dict) -> str:
        return fingerprint([row['input_hash'], row['message'], row['proposal'], row['draft']])

    def edit(self, key: str, draft: str):
        row = self.get(key)
        draft = validate_draft(json.loads(row['message'])['body'], draft)
        with self.db:
            self.db.execute("UPDATE reviews SET draft=?,state='pending',approval_hash=NULL,reviewer=NULL WHERE input_hash=?", (draft, key))

    def approve(self, key: str, reviewer: str):
        if not isinstance(reviewer, str) or not reviewer.strip() or len(reviewer) > 100:
            raise ValidationError('Reviewer label is required')
        row = self.get(key)
        with self.db:
            self.db.execute("UPDATE reviews SET state='approved',approval_hash=?,reviewer=? WHERE input_hash=?",
                (self.approval_payload(row), reviewer, key))

    def export(self, key: str) -> bytes:
        row = self.get(key)
        if row['state'] not in {'approved', 'exported'} or row['approval_hash'] != self.approval_payload(row):
            raise ValidationError('Current content requires approval')
        source = json.loads(row['message'])
        validate_draft(source['body'], row['draft'])
        result = EmailMessage(policy=policy.SMTP)
        result['From'] = address(source['recipient'])
        result['To'] = address(source['sender'])
        result['Subject'] = 'Re: ' + source['subject']
        result['Message-ID'] = '<' + key + '@demo.example.com>'
        result.set_content(row['draft'])
        with self.db:
            self.db.execute("UPDATE reviews SET state='exported' WHERE input_hash=?", (key,))
        return result.as_bytes()
