# CEE Product Portfolio and Roadmap v0.1

**Document status:** Product-direction baseline for engineering review.  
**Runtime status:** This document records targets and boundaries; it does not mean the listed profiles or integrations are implemented or commercially validated.

## 1. Product in customer language

CEE helps an organization or professional reconcile what different parties claim with the records and evidence that support those claims. It identifies matches, discrepancies, missing evidence, and unresolved items, and preserves the source and calculation behind each result.

The customer buys a concrete review outcome, not a generic "evidence engine":

- an auditor gets a traceable queue of financial exceptions to examine;
- a researcher gets a source-and-claim review;
- a funder gets a cross-party view of project delivery evidence;
- a project owner gets a calculated delivery or completion ratio;
- an employer or institution can later verify a credential against its issuer;
- an insurer can later reconcile a medical claim against the underlying request and service records.

CEE is decision support. It does not independently issue an audit opinion, legal ruling, medical judgment, or finding of fraud.

## 2. Commercial priority: legal accountants and audit professionals

**Primary commercial validation target:** legally recognized accountants, statutory auditors, forensic accountants, and audit firms.

The initial product concept is an **Accounting Evidence Reconciliation Workbench**. It is not an accounting ledger, bookkeeping package, ERP, or autonomous auditor.

### Customer problem

During an audit or investigation, supporting records are distributed across contracts, purchase orders, invoices, delivery and acceptance records, supplier statements, bank/payment records, credit notes, and accounting entries. Reviewing each document in isolation can miss a mismatch across the transaction chain.

### Initial reconciliation workflows

1. **Purchase-to-payment:** contract or purchase order ↔ invoice ↔ delivery / acceptance record ↔ payment.
2. **Supplier statement reconciliation:** supplier statement ↔ invoices ↔ credit notes ↔ recorded payments.
3. **Duplicate and repeated claims:** identify repeated invoice identifiers, amounts, dates, or document fingerprints for human review.
4. **Price and quantity variance:** compare agreed rates and quantities with invoiced and accepted quantities, using explicit units and contract amendments.
5. **Payroll evidence (later scoped):** approved employee/payroll records ↔ attendance or service records ↔ payroll calculation ↔ payment evidence.
6. **Project expenditure evidence:** approved budget or contract line ↔ supporting purchases / services ↔ proof of delivery or service ↔ payment.

### Output

The product should produce a reviewable exception file, not a fraud verdict:

- matched records and the matching rule used;
- unmatched or duplicate-looking records;
- price, quantity, date, identity, and arithmetic variances;
- evidence present, missing, rejected, or conflicting;
- source references and reproducible calculations;
- reviewer disposition, explanation, and audit trail.

The licensed accountant or auditor remains responsible for materiality, sampling, professional judgment, fraud assessment, and the final audit opinion. CEE must not label a discrepancy as fraud merely because a mismatch exists.

### First implementation boundary

Start with structured, user-supplied records and deterministic matching. Do not start by promising universal document understanding, automatic fraud detection, direct access to every bank, or a replacement for professional audit software. Add document extraction and external connectors as separately tested services.

## 3. Other product directions

### 3.1 Research evidence review

**Audience:** researchers, universities, journals, research offices, and funders.

**Customer outcome:** check whether cited sources exist and whether the supplied source text contains the claim's key lexical, numeric, and phrase anchors; expose missing or conflicting support for expert review.

**Current implementation:** research.claim_source_review is experimental and limited to deterministic lexical/numeric-anchor diagnostics. It does not establish semantic entailment, truth, source authority, or thesis quality.

Next increments may include bibliographic resolution, source versions, counterevidence, dataset checks, reproducible analysis, and methodology review. Each requires its own acceptance tests and expert-adjudicated cases.

### 3.2 Civil-society and funded-project assurance

**Audience:** funders, civil-society organizations, program managers, implementers, and authorized intermediaries.

**Customer outcome:** reconcile the commitment, reported progress, expenditure, delivery, and beneficiary/output evidence submitted by participating parties.

A case may involve a funder / commissioning organization, an implementer, and an intermediary or supervisor. The model must support a variable number of parties, not hard-code exactly three. Each submission must retain the submitting party, role/capacity, source, time, and review history. One party must not silently overwrite another party's evidence. Disputes and responses remain visible.

The project-workflow layer may collect evidence such as agreements, budgets, work plans, invoices, procurement records, delivery notes, acceptance minutes, inspection reports, beneficiary/output records, and progress reports. Which evidence is required depends on the project and its approved terms; no universal checklist is assumed.

**Lifecycle:** planned profile / workflow. Not implemented by the current kernel.

### 3.3 Supplier delivery ratio — narrow scope only

CEE will not build warehouse management, inventory control, stocktaking, warehouse operations, or manufacturing execution software.

The retained scope is limited to arithmetic derived from agreed supplier quantities and admitted delivery / acceptance records. Keep these measures distinct:

- delivered_ratio = delivered_quantity / contracted_quantity × 100
- accepted_ratio = accepted_quantity / contracted_quantity × 100

The calculation is valid only when the approved contracted quantity is positive. It must use the applicable approved contract version, matching unit and scope, deduplicated delivery events, and explicit amendments. If the denominator is zero, missing, or ambiguous, return a non-calculable result rather than a percentage. Over-delivery may be shown as a value above 100%; it must not be silently capped. A delivered quantity is not automatically an accepted quantity. The ratio is a transparent metric, not a broad supplier trust score or prediction.

**Lifecycle:** planned narrow capability associated with procurement / commitment workflows; not a warehouse product and not implemented as a separate runtime profile in v0.1.

### 3.4 Construction and milestone completion ratio

Construction progress is a separate measurement problem from supplier delivery. It should use a pre-approved bill of quantities (BOQ), contract milestones, or another explicit measurement baseline.

For BOQ-based contracts, preserve per line item:

- approved contract quantity, unit, and rate;
- claimed executed quantity;
- measured quantity and the measurement record;
- accepted quantity and the authorized inspection / engineer / consultant disposition;
- approved variations and the contract version to which they apply.

A value-weighted accepted completion ratio may be calculated as:

**accepted completion ratio = sum(accepted quantity × approved rate) / sum(approved contract quantity × approved rate) × 100**

The denominator must be positive. If the contract instead defines fixed milestone weights, use the approved milestone weights and record that calculation method. Do not mix measurement bases within one result.

Show claimed, measured, and accepted progress separately. Invoices or progress narratives alone do not prove physical completion. Relevant evidence may include BOQ and drawings, site measurement sheets, inspection and test records, engineer / consultant certificates, acceptance minutes, approved change orders, and dated site evidence. Photos can support review but should not be the sole proof of quantity or quality.

**Lifecycle:** planned within the project evidence review workflow; not part of warehouse management and not implemented in v0.1.

## 4. Later opportunities (not current commitments)

| Opportunity | Possible customer outcome | Main dependency / boundary |
|---|---|---|
| Credential and certificate verification | Match certificate identity, award, grade, issue date, and status against the issuing institution's authoritative record | Authorized issuer registry or verification endpoint; no "fake" verdict merely because a source is unavailable |
| Legal and civil-record archive search | Search authorized marriage, property, or other record archives and compare candidate records and document chains | Lawful access, source authority, archival digitization, and jurisdiction-specific legal review; CEE does not decide ownership or marital status |
| Healthcare / insurance claim review | Reconcile clinical request, authorization where applicable, dispensed / performed service, and claim | Healthcare integrations, privacy controls, terminology mapping, and qualified clinical review; CEE does not make autonomous medical-necessity decisions |
| Insurance claim review outside healthcare | Compare policy, incident evidence, assessment, invoices, repair, and requested compensation | Insurer data access and policy-specific adjudication rules |

These opportunities remain roadmap candidates until a specific customer, authoritative data source, lawful access route, and testable acceptance contract are identified.

## 5. Cryptographic roadmap — deliberately deferred

### Current capability

The current prototype uses SHA-256 digests for artifact/result integrity and reproducibility. A hash is not encryption, does not conceal document contents, and does not independently prove who created a document or whether its statements are true.

### Future direction

A future protected-evidence capability may build on the origin-controlled, request-registered encrypted-package concept previously explored in PayLock: an evidence package is bound to the original party registered in the request, and opening it must verify that registered origin identity rather than merely accepting a link or document identifier.

This is a roadmap item, not part of the current CEE implementation. It must remain separate from PayLock's runtime and repository until a dedicated design and threat review approves any integration. Before implementation, define at minimum key custody, identity binding, delegation, revocation, recovery, audit logging, metadata leakage, retention, and failure handling. Do not claim that cryptography alone makes a source authentic or its content true.

Ordinary transport and storage security will still be mandatory before any real sensitive-data deployment; that baseline is not the advanced cryptographic product feature described above.

## 6. Explicit exclusions

- Warehouse management, inventory balances, stocktaking, and factory execution.
- General ledger, bookkeeping, ERP replacement, payment gateway, or bank custody.
- Autonomous audit opinions, fraud accusations, legal judgments, or medical decisions.
- A universal score that collapses lexical match, delivery percentage, audit exceptions, source authority, and domain verdicts.
- Treating unavailable records as proof that an event did not happen.
- Treating a document hash as proof of authorship, authenticity, or truth.

## 7. Product and engineering sequence

1. **Now — close the product boundary:** preserve the current deterministic commitment kernel and experimental research profile; record the product portfolio and exclusions.
2. **First commercial validation — accountants:** interview legally recognized accountants / audit firms; obtain permission to use de-identified sample transaction packs; agree the first reconciliation cases and independently reviewed expected exceptions.
3. **First domain increment — accounting reconciliation contract:** define canonical transaction records, source links, matching rules, exception types, reviewer dispositions, and golden tests. Start with structured records before complex extraction.
4. **Evidence intake increment:** add document ingestion and extraction as separately testable services, preserving original artifacts, page/row locators, extraction provenance, and human correction.
5. **Multi-party project workflow:** add variable participant roles, submission boundaries, and project evidence review for civil-society / funded projects.
6. **Research expansion:** add bibliographic/source authority and counterevidence only with domain-specific validation.
7. **Later integrations:** credential issuers, legal archives, healthcare / insurers, and other external record systems after access and privacy requirements are confirmed.
8. **Cryptographic protection:** design and threat-review the origin-controlled protected-evidence capability as a separate future phase.

No roadmap item changes the existing commitment truth table or makes a planned profile executable by declaration.
