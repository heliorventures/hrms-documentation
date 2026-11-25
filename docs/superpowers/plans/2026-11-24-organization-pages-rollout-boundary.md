# Organization pages: proposed rollout boundary

Status: local preparation only. This document authorizes no deployment.

The navigation change can ship independently of tenant email. It changes UI source only: preserve the services, database schemas and grants, role assignments, organization memberships, workers and financial workflows. No database operation is required for this page split.

Before requesting production approval:

1. Finish the scoped tests, build, lint and independent whole-feature review. Record exact results and any unrelated baseline failures.
2. Review local desktop/mobile and dark-mode behavior. Current component-test evidence is separate from browser evidence.
3. Build a uniquely tagged UI image from the reviewed source and record its digest, archive checksum and static assets. Never overwrite a deployed tag.
4. Collect current read-only runtime metadata and bind the proposed transition to the current two UI containers, Compose image fields and checksum. Include any tenant-email UI changes in the review if they share the image.
5. Prepare an exact reviewed installer that loads the pinned image and replaces only the two UI containers serially. Verify all live company roots, sign-in routing, Organization routes and static asset health; preserve every other container identity.
6. Prepare conditional restoration of the previous UI image and public image/checksum fields only after confirmed replacement and unchanged-state checks. An uncertain Docker result stops for readback.
7. Present that concrete scope for production approval. A short UI retry may be necessary during replacement. No application password or real email is required to load the image.

User acceptance after an approved rollout: Workspace contains daily work; Settings separates role definitions and scoped assignments; My organization access remains reachable without membership. Existing business and metadata permissions remain independent. Check current pending-command references without resubmitting any business action.
