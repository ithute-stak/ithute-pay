# Nedbank merchant agreement compliance workstream

Source: merchant onboarding pack supplied by operator on 4 December 2026
(21 scanned pages). Page references below are PDF page numbers. The pack
contains incomplete fields and a blank bank execution section. It is not
proof of final approval. Do not store the signed scans, personal identifiers,
bank account details or credentials in this repository.

## Agreement-derived acceptance criteria

| Source | Requirement in supplied pack | IthutePay acceptance evidence still needed |
|---|---|---|
| Pages 2 and 6, manual voucher addendum | Manual/card-not-present entry requires authorization; zero floor limit | Acquirer confirmation of permitted CIT/MIT/recurring products; no fallback to manual card entry |
| Pages 10–11, clauses 5 and 5.7 | Merchant identification, customer contact, refund/return terms and secure card data | Merchant-specific checkout disclosures and verified data handling |
| Page 12, clauses 8–11 | Disputes, zero floor limits, authorization, transaction records and PCI DSS | Dispute workflow, verified authorization, retention and incident response policies |
| Page 13, clauses 11.12, 12, 13.1 | 3D Secure for applicable real-time e-commerce and bank-approved infrastructure/certificate | Verified 3DS authentication and correlation; independent infrastructure approval |
| Pages 14–15, clause 18 | Refund using applicable e-commerce facility rather than cash | Original transaction binding and approved refund workflow |
| Page 21, Annexure A | Merchant fees and volume-based pricing | Final negotiated local provider tariff and separate IthutePay commission |

The supplied pack refers to South African legal and commercial terms,
including rand pricing and South African domicile provisions. Nedbank
must confirm which terms apply to the Lesotho business, LSL settlement,
merchant-of-record responsibilities and authorization to serve multiple
merchants. Do not treat a standard merchant agreement as PayFac permission.

## New release gates

- acquirer_3ds_and_card_not_present_policy: verify real-time authentication
  requirements and permitted stored-credential/MIT scenarios; the existing
  offline 3DS parser validates shape only, not authenticity.
- pci_dss_and_incident_response_assessment: document PCI scope, secure
  processing, incident reporting and remediation obligations under the
  applicable agreement. Do not retain CVV, PIN or track data.
- transaction_retention_and_dispute_controls: validate the local retention
  policy, record access, evidence of delivery and dispute handling. The
  supplied pack mentions three-year records and a 180-day dispute window;
  do not hard-code these as universal local legal limits.
- lesotho_multi_merchant_acquiring_authority: obtain bank approval for
  Lesotho merchant onboarding, LSL and the intended settlement model.

All four are external-assessment blockers, not certification claims.
The offline release candidate remains at 7c8f38b61e0c44cb9473097bd70e3f1b1aec7e0f.
This follow-up work does not enable real card transactions, change fees,
send correspondence, deploy or modify LoanHub.
