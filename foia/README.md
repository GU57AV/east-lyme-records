# Freedom of Information requests and responses

Requests made under Connecticut's Freedom of Information Act (CGS § 1-200 et seq.), with the agency's
responses, kept here so anyone can read what was asked, what came back, and how long it took. The
[index](INDEX.md) is rebuilt automatically on every archive run.

## Adding a request

1. Copy the [`_template`](_template) folder and rename it `YYYY-MM-DD_agency_short-subject`, using the date
   the request was sent, for example `2026-12-01_first-selectman_speed-camera-contract`.
2. Fill in `request.json` (dates as `YYYY-MM-DD`; leave a date `null` until it happens). `status` is one of
   `pending`, `partial`, `complete`, `denied`, `withdrawn`, or `appealed`.
3. Add the files: the request as sent (`request.pdf` or `request.md`), then each response and its
   attachments, named so they sort in order, for example `2026-12-08_response.pdf`,
   `2026-12-08_attachment-1_contract.pdf`.
4. Commit. The next archive run adds the request to the index and adds every file's fingerprint to the
   next blockchain-timestamped manifest, so it can be shown later that the files haven't changed.

**Before uploading,** black out personal information that isn't yours to publish: home addresses, phone
numbers, personal email addresses, and anything the agency redacted or that is exempt under § 1-210(b).
Your own name as the requester is up to you.

## Contributing a request

Anyone can add a request they made to an East Lyme agency, with what came back:

- **Easiest:** open the [FOIA submission form](https://github.com/GU57AV/east-lyme-records/issues/new?template=foia-submission.yml)
  (a free GitHub account is needed), fill in the agency, dates and status, and drag in the files. **The form is
  public as soon as it's submitted,** so black out personal information first: home addresses, phone numbers,
  personal email addresses, anything about minors, and your own contact details.
- **For GitHub users:** fork the repository, add a folder as described above, and open a pull request.

Every submission is reviewed before it's posted. Files are posted as the agency produced them, apart from
redactions, and each folder's `request.json` records who contributed it (`submitted_by`: a name, or
"anonymous"). Contributors' contact details are never published.

## Deadlines to watch

An agency must respond promptly. If it neither provides the records nor denies the request in writing
within four business days, the request can be treated as denied (CGS § 1-206(a)), and an appeal to the
[Freedom of Information Commission](https://portal.ct.gov/foi) must be filed within 30 days of the denial
(§ 1-206(b)). The index counts business days from sending to the first response.
