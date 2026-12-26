import copy
from email.message import EmailMessage
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
from src.email_workflow import ReviewStore, ValidationError, address, parse_message, protected_values, validate_draft, validate_proposal

class WorkflowTests(unittest.TestCase):
    def setUp(self):
        self.message=parse_message((Path(__file__).parents[1]/'examples/request.eml').read_bytes())
        self.proposal={'role':'customer','intent':'request_quote','quote':'Please quote 24 units'}
        self.draft='Thank you. '+self.message['body']
        self.store=ReviewStore()

    def test_mime_parsing(self):
        self.assertEqual(self.message['sender'],'buyer@example.com')
        self.assertFalse(self.message['incomplete'])

    def test_html_strips_active_content(self):
        mail=EmailMessage();mail['From']='a@example.com';mail['To']='b@example.com';mail['Subject']='Demo'
        mail.set_content('<p>Hello</p><script>hidden()</script><style>hidden</style>',subtype='html')
        self.assertEqual(parse_message(mail.as_bytes())['body'],'Hello')

    def test_attachment_requires_review(self):
        mail=EmailMessage();mail['From']='a@example.com';mail['To']='b@example.com';mail['Subject']='Demo'
        mail.set_content('Please quote 24 units');mail.add_attachment(b'abc',maintype='application',subtype='octet-stream',filename='demo.bin')
        message=parse_message(mail.as_bytes());self.assertTrue(message['incomplete'])
        with self.assertRaises(ValidationError):validate_proposal(self.proposal,message)

    def test_missing_headers(self):
        with self.assertRaises(ValidationError):parse_message(b'Subject: demo\n\nbody')

    def test_oversize_message(self):
        with self.assertRaises(ValidationError):parse_message(b'x'*262145)

    def test_duplicate_header_rejected(self):
        raw=(Path(__file__).parents[1]/'examples/request.eml').read_bytes()
        with self.assertRaises(ValidationError):parse_message(b'From: other@example.com\n'+raw)

    def test_evidence_must_exist(self):
        self.proposal['quote']='invented evidence'
        with self.assertRaises(ValidationError):validate_proposal(self.proposal,self.message)

    def test_extra_keys_rejected(self):
        self.proposal['approved']=True
        with self.assertRaises(ValidationError):validate_proposal(self.proposal,self.message)

    def test_unknown_role_rejected(self):
        self.proposal['role']='administrator'
        with self.assertRaises(ValidationError):validate_proposal(self.proposal,self.message)

    def test_changed_message_hash_rejected(self):
        self.message['body']+=' Changed.'
        with self.assertRaises(ValidationError):validate_proposal(self.proposal,self.message)

    def test_proposal_label_types(self):
        self.proposal['role']=[]
        with self.assertRaises(ValidationError):validate_proposal(self.proposal,self.message)

    def test_number_change_rejected(self):
        with self.assertRaises(ValidationError):validate_draft(self.message['body'],self.draft.replace('24','25'))

    def test_link_change_rejected(self):
        with self.assertRaises(ValidationError):validate_draft(self.message['body'],self.draft.replace('/catalog','/other'))

    def test_number_multiplicity(self):
        self.assertNotEqual(protected_values('24 24'),protected_values('24'))

    def test_duplicate_is_idempotent(self):
        key,created=self.store.submit(self.message,self.proposal,self.draft)
        again,created_again=self.store.submit(self.message,self.proposal,self.draft)
        self.assertTrue(created);self.assertFalse(created_again);self.assertEqual(key,again)

    def test_export_requires_approval(self):
        key,_=self.store.submit(self.message,self.proposal,self.draft)
        with self.assertRaises(ValidationError):self.store.export(key)

    def test_edit_invalidates_approval(self):
        key,_=self.store.submit(self.message,self.proposal,self.draft);self.store.approve(key,'Reviewer')
        self.store.edit(key,'Updated. '+self.message['body'])
        with self.assertRaises(ValidationError):self.store.export(key)
        self.assertEqual(self.store.get(key)['state'],'pending')

    def test_tamper_invalidates_approval(self):
        key,_=self.store.submit(self.message,self.proposal,self.draft);self.store.approve(key,'Reviewer')
        self.store.db.execute('UPDATE reviews SET draft=? WHERE input_hash=?',('Changed. '+self.message['body'],key))
        with self.assertRaises(ValidationError):self.store.export(key)

    def test_export_is_local_and_repeatable(self):
        key,_=self.store.submit(self.message,self.proposal,self.draft);self.store.approve(key,'Reviewer')
        with patch('socket.socket',side_effect=AssertionError('Network forbidden')):
            output=self.store.export(key);self.assertEqual(output,self.store.export(key))
        self.assertIn(b'To: buyer@example.com',output);self.assertEqual(self.store.get(key)['state'],'exported')

    def test_sql_parameters_do_not_execute(self):
        with self.assertRaises(ValidationError):self.store.get("'; DROP TABLE reviews;--")
        self.assertEqual(self.store.db.execute('SELECT COUNT(*) FROM reviews').fetchone()[0],0)

    def test_sqlite_reopen(self):
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/'demo.sqlite';db=sqlite3.connect(path);store=ReviewStore(db)
            key,_=store.submit(self.message,self.proposal,self.draft);store.approve(key,'Reviewer');db.close()
            reopened=sqlite3.connect(path)
            self.assertIn(b'To:',ReviewStore(reopened).export(key));reopened.close()

    def test_header_injection(self):
        with self.assertRaises(ValidationError):address('a@example.com\r\nBcc: b@example.com')

    def test_multiple_recipients(self):
        with self.assertRaises(ValidationError):address('a@example.com,b@example.com')

    def test_unknown_review(self):
        with self.assertRaises(ValidationError):self.store.approve('missing','Reviewer')

if __name__=='__main__':unittest.main()
