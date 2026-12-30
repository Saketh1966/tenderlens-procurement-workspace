# TenderLens Data Card — UK Contracts Finder OCDS

## Source & License
- **Dataset**: UK Contracts Finder OCDS Public Notices
- **Documentation**: https://www.gov.uk/government/publications/open-contracting
- **OCDS API**: https://www.contractsfinder.service.gov.uk/Published/Notices/OCDS/Search
- **License**: Open Government Licence v3.0 (Crown Copyright) (http://www.nationalarchives.gov.uk/doc/open-government-licence/version/3/)
- **Ingestion Timestamp (UTC)**: `2026-12-30T10:49:43+00:00`
- **Raw Sample File**: `ocds_notices_raw.json` (1,899,152 bytes)
- **Raw SHA-256**: `208ec46644a71e7557ef5f897b5efb65108dfa74d9fb3d2ab2261ee5e3d197ba`

## Ingestion, Deduplication & Unknown-Field Audit
- **Raw OCDS Releases Fetched**: `400`
- **Canonical Unique Notices (`ocid`)**: `350`
- **Upsert Breakdown**: inserted=`350`, version_updated=`0`, duplicate_skipped=`15`, stale_ignored=`35`
- **Missing Value (`UNKNOWN`)**: `34`
- **Missing Submission Deadline (`UNKNOWN`)**: `0`
- **Missing SME Flag (`UNKNOWN`)**: `0`
- **Stale / Completed / Awarded Notices Flagged**: `258`
- **Notices With HTML/Unsafe Patterns Sanitized**: `0`

## Scope & Safety Disclaimers
- Bounded public OCDS API sample; **no scraped private portals and no automated tender submission**.
- Missing criteria explicitly evaluate to `UNKNOWN` rather than inferred eligibility.
