# About East Lyme Watch

**This is not an official Town of East Lyme website.** It's an archive run by a resident that keeps a copy of
the public records the Town and the Board of Education post online: every agenda and set of minutes from all
of the Town's boards and commissions, the Board of Education's meeting records, the Town's budget documents,
and the Town Charter and Code. The Town's own website, [eltownhall.com](https://eltownhall.com), is the
official source.

## What it does

The archive checks the Town's website several times a day and saves a copy of every new document. It notes
when it first found each one and takes a digital "fingerprint" of it, so it's possible to tell later whether
a document was changed, replaced or taken down. Documents the Town removes stay here, marked as removed.

Every document page links to the Town's original file. If this site and the Town's file ever disagree, the
Town's file is the official one. The document's page here shows whether and when it changed.

## Finding things

- **[Boards](/records/):** every board and commission, with its documents newest first.
- **[Search](/search/):** find documents by title, board and date. The search box at the top of every page
  does the same.
- **[Budget](/budget/):** the Town and school budget documents by fiscal year, and short updates on what
  changed each time new ones are posted, and how the budget has grown compared with property values.
- **[Grants](/grants/):** grants the Town gave to organizations, as recorded in the minutes, with a calculator
  to add them up by organization and years, and each organization's listed officers.
- **[Charter & Code](/charter_code/):** the Town Charter and Code of Ordinances, section by section.
- **[FOIA](/foia/):** Freedom of Information requests to East Lyme agencies and what came back.
- **[Downloads](/downloads/):** everything at once, as a spreadsheet, a zip of every document's text, or a
  searchable database, rebuilt every day.

## Reports

These are produced automatically from the records and updated as new documents come in:

- **[Weekly recap](reports/recap/README.md):** a short article each week about what the boards did. It's
  drafted by an AI model from the week's agendas and minutes, with every statement linked to its source,
  and checked before it's published.
- **[Budget updates](reports/budget/README.md):** what changed when new budget documents are posted, and
  what explanation, if any, the documents give. Every amount is checked against the document it comes from.
- **[Transparency scorecard](reports/scorecard.md):** for each board, how often agendas and minutes were
  posted, and posted on time.
- **[Posting deadlines](reports/compliance.md):** agendas or minutes that appear to have been posted late
  under Connecticut's Freedom of Information Act (agendas 24 hours before a meeting, minutes within seven
  days). A flag is a lead to look into, not a finding; each one shows the evidence.
- **[Upcoming deadlines](reports/upcoming.md):** what's due in the next seven days.
- **[Town calendar check](reports/calendar.md):** meetings on the Town calendar compared with what's posted.
- **[Ordinances](reports/ordinances.md):** ordinances the Board of Selectmen enacted, with their notices.
- **[Topics](reports/topics.md):** documents mentioning watched topics, such as speed cameras or executive
  sessions.
- **[Recusals](reports/recusals.md):** each time the minutes record a member stepping aside from a matter.
- **[Boards and members](reports/directory.md):** current members, terms and contacts.
- **[Potential conflicts of interest](reports/conflicts.md):** unconfirmed starting points for research,
  not findings.

## What the dates mean

- **"Archived"** is when this archive first found a document. That isn't necessarily when the Town posted it.
- Documents already online when the archive started watching a board (late November 2026) can only be shown
  to have existed by that date.
- For documents posted since then, the posting time falls between the last check that didn't find the
  document and the first one that did. The posting-deadline report uses both.

## Checking that a document is genuine

Each document page shows its **fingerprint** (SHA-256): a 64-character code worked out from every byte of
the file. Change one letter and the code is completely different. To check a copy you have:

- **Windows:** open the Start menu, type `cmd`, press Enter, type `certutil -hashfile ` (with a space at the
  end), drag the file into the window, type ` SHA256` and press Enter.
- **Mac:** open **Terminal**, type `shasum -a 256 ` (with a space at the end), drag the file into the window
  and press Enter.

If the code matches the one on the document's page, it's the identical file.

The archive also proves its records weren't changed or backdated later, even by whoever runs it: each list of
fingerprints is timestamped on the Bitcoin blockchain through the free public service
[OpenTimestamps](https://opentimestamps.org). The [proofs page](manifests/PROOFS.md) lists each proof.

## Getting updates

Paste one of these into any news-reader (RSS) app, such as Feedly, Inoreader or NetNewsWire:

- **Weekly recap:** `https://eastlyme.org/recap.xml`
- **Budget updates:** `https://eastlyme.org/budget.xml`
- **New documents:** `https://raw.githubusercontent.com/GU57AV/east-lyme-records/main/feeds/documents.xml`
- **Alerts** (possible missed deadlines, watched topics, documents changed or removed):
  `https://raw.githubusercontent.com/GU57AV/east-lyme-records/main/feeds/alerts.xml`
- **Weekly digest:** `https://raw.githubusercontent.com/GU57AV/east-lyme-records/main/feeds/digest.xml`.
  To get it by email, sign up with a free RSS-to-email service such as [follow.it](https://follow.it) and
  give it this address.

## Problems and questions

Found a missing document, a garbled text copy or a broken link? Email
[hello@eastlyme.org](mailto:hello@eastlyme.org).

## How it's built

Everything here is open: the program that collects the records, every saved copy and its full history are
public on [GitHub](https://github.com/GU57AV/east-lyme-records), where the
[technical details](https://github.com/GU57AV/east-lyme-records#how-it-works-technical-details) also explain
how to run your own copy. The text is released under the license described there.
