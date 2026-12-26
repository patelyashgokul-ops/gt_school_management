# School Management System

Odoo 20 Community • Golok Technology • USD 299 • OPL-1

## Install and prepare

Back up the database and filestore. Put gt_school_management on the custom addons path, restart Odoo, update Apps and install School Management System. Install a working PDF engine for printed documents. Use a staging database first. Configure a company for each school, including its currency and the timezone on its contact. The default timezone is UTC. Choose that company first in the company selector.

Assign School groups through Settings > Users. Administrator configures years, grades, subjects, sections, teachers, calendar, routes and stops. Registrar manages admissions, guardian proposals, withdrawals and bus allocations. Teacher records attendance and marks. Principal approves access, publishes results and confirms progression. Transport reads assigned routes. Finance also needs native Invoicing rights. Grant any additional accounting permissions separately. Use separate accounts for proposal and approval.

## Walkthrough with fictitious data

1. Under School > Settings create 2026-27 and 2027-28 with non-overlapping dates. Use codes Y7 and Y8. Set working weekdays to 12345 for Monday to Friday. Use Calendar for holidays and exceptions. Assign Grade 7 sequence 10 and Grade 8 sequence 20, create section A for each with positive capacity and open the years.
2. In Applications enter S-007, Meera, Grade 7 A, start date and an independently verified billing contact. Check the billing box, save, review and admit. Section Roster retains the original class and payer. Reuse the admission number for the same pupil only.
3. Use native portal provisioning on an existing contact. Registrar selects that exact contact and portal user in Guardian Access, the specific years, dates and independent academic and fee grants. Principal reviews and approves. Use a new proposal for new years. Revoke old access when replacing a guardian. A withdrawal date is inclusive and triggers a review. The My School page at /my/school uses the live authorization. Native invoice access still follows Odoo's own contact rules. Keep unrelated billing contacts in separate commercial hierarchies.
4. In Academics assign a Teacher user twice for Maths, as class teacher and subject teacher. Use minutes from local midnight for Timetable. Save a daily sheet before entering its lines. Mark and finalize each teaching day. Eighteen present and two absent give 90%. Excused entries do not count. Submit corrections with reasons.
5. Principal creates the exam and adds the subject with maximum 100 and its teacher. Teacher sets Scored and enters 82 in Mark Entry. Principal submits and publishes. Absence has its own status. Select a published exam, enter the reason and revise to start a new version. The old version remains visible until republication.
6. Set up a route, transport user and ordered stops. Registrar assigns passengers by direction and date range. Shorten the previous allocation before transfer. Withdrawal ends an active ride and cancels future allocations while preserving their original dates. For a dated manifest, save a Passenger List and use Print.
7. Use the Overview buttons to check work queues. From a roster section, finalized sheet, published result, passenger list or charge, use Print for the relevant report. Portal users can print the authorized My School page from their browser.

## Billing and progression

Configure a chart of accounts, sales and bank journals, income and receivable accounts, service product, taxes, payment terms and a payment method with an outstanding or bank account. Use generic invoice descriptions without student or class details. Verify computed taxes and the approved gross total before posting. A mismatch blocks creation. Keep category and period codes consistent across plan revisions.

Finance creates a Fee Plan and a Billing Review with selected enrollments. Generate once. Open the draft from Fee Statements, post in Odoo and register a partial payment, keeping the difference open. In INR use 30,000 billed and 20,000 applied. Unmatched payments can remain pending. An open invoice balance comes from native residuals. A credit already reconciled is counted once. Unused linked credit is shown separately. Use Needs Finance Review for ambiguous allocations. Open Unallocated Payer Receipts to review excess receipts for the whole billing contact. A write-off is shown separately when the entire counterpart belongs to one invoice. Ambiguous splits stay under Other allocations. Refunds paid and unapplied credit do not reduce the open balance twice. Use a native reversal for refunds. For a cancelled original enter a replacement reason and use Replace. History retains prior moves.

The daily job reviews 100 charges per school per batch and schedules remaining work through Odoo cron progress. Select an override finance owner on a statement to reassign its task. Monitor scheduled action errors and verify plan owners. Review bank matching when cash and outstanding differ. Before closing a year finish sheets, revisions and promotions. In Promotion Review choose the source, optional students and destination, then preview. Review balances and missing results and enter exception reasons. To mix outcomes, preview a separate decision for each subset and use Confirm Selected Decisions on the list. All selected decisions commit together. If the preview changed create another review. Repeating uses the same grade next year. Leaving and graduation have no destination. Add separate guardian authorization and bus and billing records for the new year. Settle the old 10,000 against the original invoice even after closure.

## Maintenance

Keep database and matching filestore backups. Upgrade with Odoo's module update on a restored staging copy, compare original IDs, residuals, published versions, access grants and scheduled actions, then repeat in a maintenance window. Restore the matching backup for rollback. Uninstall removes school records and their audit links. Never uninstall to upgrade.

If menus are absent check group membership and active company. Check dates, open years, assignments, role and capacity on validation errors. An empty portal requires exact approved links and enrolled years. No GPS, biometric devices, public enrollment, automatic grading, automatic posting, payment gateway or outbound parent reminders are included. Custom integrations and data migrations require separate work.

Support via patelyash.gokul@gmail.com. Include the module version, Odoo build, steps and redacted errors. Do not send pupils' records or credentials.
