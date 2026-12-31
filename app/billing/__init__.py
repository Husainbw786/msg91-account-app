"""Billing requests: sales emails become tickets that accounts checks, answers and follows to a recorded payment.

  rules.py    which company bills, KYC, what is still missing (plain code, no AI, no I/O)
  extract.py  reads one email into fields (AI when available, labelled lines otherwise; code checks every AI answer)
  mail.py     the mailboxes, through viaSocket's Gmail app
  tickets.py  tickets, settings and every change to them
  clients.py  who was billed before, and their KYC
  sync.py     turns new emails into tickets
  giddh.py    Giddh's API: companies, customers, invoices, payments
  giddh_mcp.py  the way to Giddh: its MCP server, with a sign-in on Giddh's page
  books.py    a ticket's invoice and receipt in Giddh, one step at a time
  reminders.py  automatic reminders for unpaid invoices
  table.py    the columns people read in the DB Dash table
  routes.py   the web API
"""
