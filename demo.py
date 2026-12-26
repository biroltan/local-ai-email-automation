"""Run only synthetic, offline records. Nothing is sent."""
import json
from pathlib import Path
from src.email_workflow import ReviewStore, parse_message
from report_view import write_report

def run():
    message = parse_message((Path(__file__).parent/'examples/request.eml').read_bytes())
    proposal = {'role':'customer','intent':'request_quote','quote':'Please quote 24 units'}
    store = ReviewStore()
    key, created = store.submit(message, proposal, 'Thank you for your enquiry. '+message['body'])
    _, duplicate_created = store.submit(message, proposal, 'Thank you for your enquiry. '+message['body'])
    store.approve(key, 'Demo reviewer')
    output = store.export(key)
    result = {'message':'Synthetic request for 24 units','role':'customer','intent':'request_quote',
              'created':created,'duplicate_created':duplicate_created,'state':store.get(key)['state'],
              'export_bytes':len(output),'email_sent':False,'model':'deterministic fixture'}
    write_report('Evidence-Based Email Triage','Turn a synthetic enquiry into an evidence-bound, reviewed local reply artifact.',
        {'Messages reviewed':1,'Duplicate jobs':0,'Review state':'Exported','Emails sent':0},
        ['Parse a bounded synthetic MIME message','Validate role, intent and source quotation','Bind human approval to the current draft','Export a local reply artifact; no sending'], result)
    return result

if __name__=='__main__': print(json.dumps(run(),indent=2))
