"""Billing requests: sales emails become tickets that accounts checks, answers and follows to a recorded payment.

  rules.py    which company bills, KYC, what is still missing (plain code, no AI, no I/O)
  extract.py  reads one email into fields (AI when available, labelled lines otherwise; code checks every AI answer)
  mail.py     the mailboxes, through viaSocket's Gmail app
  tickets.py  tickets, settings and every change to them
  sync.py     turns new emails into tickets
  routes.py   the web API
"""
