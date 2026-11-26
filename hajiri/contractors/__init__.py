"""
Contractor payments: paying labour suppliers, individual contractors and contract workers outside payroll.


- directory.py: the contractor's bank account (encrypted) on top of the shared directory (hajiri/workforce/catalog.py)
- tax.py: VAT and TDS from the approved statutory rules (vat.rate, contractor.tds)
- rates.py: agreed rates, dated
- services.py: payments: draft, submit, the second person's approval (workflow 'contractor_payment'), mark paid,
  corrections and the bank list
"""
