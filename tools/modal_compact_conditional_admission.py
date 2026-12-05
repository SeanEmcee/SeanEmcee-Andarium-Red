"""Credential-free, fail-closed production admission. No provider operations."""
from datetime import datetime, timezone, timedelta
import hashlib
import json
import os
from pathlib import Path
import re
from time import monotonic
from types import SimpleNamespace

from modal_compact_activation_review import authenticate_review, github_read, git, BRANCH
from modal_compact_completion import EGRESS_METRIC, check_sixth_dashboard, make_window, admit
from modal_compact_provider import APPROVAL, reviewed_approval, verify_consumed_source
from modal_prepare_once import authorized_duration
from modal_writable_push_route import push_delta

BASE='ee67b5c89048eec2336b6a4be4bc7e68be23999d'
OWNER='SeanEmcee'
DECISION='docs/modal-compact-sixth-activation-decision.json'
WORKFLOW='andarium-compact-conditional-admission-review.yml'
STEP='Test conditional admission and authenticate prior review evidence'
MARKERS=('COMPACT_CONDITIONAL_ADMISSION_GATES_PASS; NO_PROVIDER_ACCESS',
         'COMPACT_PRIOR_ACTIVATION_REVIEWS_AUTHENTICATED; PRODUCTION_LOCK_PRESERVED')
PRIOR=(
    (47432982673,145390802930,BASE,'andarium-compact-activation-review.yml',
     'Test exact activation evidence and authenticate reviewed launcher prerequisites',
     ('COMPACT_ACTIVATION_REVIEW_EXACT_RUN_JOB_STEP_AND_FAILURE_GATES_PASS; NO_PROVIDER_ACCESS',
      'COMPACT_EXACT_ACTIVATION_PREREQUISITES_REVIEWED; PRODUCTION_LOCK_PRESERVED; NO_PROVIDER_ACCESS')),
    (47432981385,145390800249,BASE,'andarium-compact-launcher-review.yml',
     'Preserve accepted source and test dormant single-use launcher',
     ('COMPACT_ACTUAL_PUSH_AND_LOCAL_SINGLE_USE_DISPATCH_PASS; NO_PROVIDER_ACCESS',
      'COMPACT_SINGLE_CREATE_CONFIG_PHASES_FAILURE_CLEANUP_AND_FINAL_RECONCILIATION_PASS; PRODUCTION_LOCK_PRESERVED')),
)
ACCEPTED_CANDIDATE='83e2ba42dba273630e6eb5626dabe6e522944d51'
PRIOR=(*PRIOR,
    (47433824713,145393774923,ACCEPTED_CANDIDATE,WORKFLOW,STEP,MARKERS),
    (47433824533,145393774796,ACCEPTED_CANDIDATE,'andarium-compact-launcher-review.yml',
     'Preserve accepted source and test dormant single-use launcher',
     ('COMPACT_ACTUAL_PUSH_AND_LOCAL_SINGLE_USE_DISPATCH_PASS; NO_PROVIDER_ACCESS',
      'COMPACT_SINGLE_CREATE_CONFIG_PHASES_FAILURE_CLEANUP_AND_FINAL_RECONCILIATION_PASS; PRODUCTION_LOCK_PRESERVED')),
)
INTEGRATION_BASE='d150ccd715f4fc84ee91cd8b2c56cca00a0d8636'
PRIOR=(*PRIOR,(47435019949,145397854965,INTEGRATION_BASE,WORKFLOW,STEP,MARKERS))
RETRY_BASE='bbd0baa3dfe7922800d7f5a8c8bf0a6b3f088377'
PRIOR=(*PRIOR,
    (47435816811,145400556185,'cba27625ba0cfbac041c336ccae53f37fe05486c',WORKFLOW,STEP,MARKERS),
    (47439518886,145413250022,RETRY_BASE,'andarium-compact-retained-repo-review.yml',
     'Verify exact retained Repo pin in preparation and recovery',
     ('RETAINED_REPO_EXACT_PRODUCTION_PIN_AND_REJECTION_PASS; NO_PROVIDER_ACCESS',)),
)
# These two successful jobs use different named steps from the source-review
# job. Authenticate their exact step receipts with the existing RunEvidence.
EXTRA=(
    (47439002945,145411479535,'6361bf47e0f2e14303195f67fc162f3a62c90af6',
     '.github/workflows/andarium-offline-repo-lfs.yml','control',
     (('Actual fresh local Repo control initialization under network isolation',
       ('ACTUAL_REPO_RETAINED_REVISION_AND_TREE_REJECTION_PASS; NO_PRODUCTION_PIN_CHANGE',)),
      ('Deliver actual missing objects from read-only donor inside network isolation',
       ('ACTUAL_PINNED_REPO_LOCAL_ONLY_SYNC_PASS path=external/chromium-webview/patches revision=ef69054c74f7d8306446969136c806738169f1e1',
        'ACTUAL_READ_ONLY_DONOR_GIT_DELIVERY_AND_OFFLINE_CHECKOUT_PASS',)))),
    (47438606716,145410142634,'799bf09ba8b31f9dd5c47bb39a51e82f9e73002f',
     '.github/workflows/andarium-source-prep-admission-evidence.yml','evidence',
     (('Read authenticated billing breakdown and exact SDK capabilities',
       ('FAILED_PREPARATION_TERMINATED=sb-01M91JG2G3JEJ19EA63KX1JDVD STATUS=137',
        'CONSUMED_PREPARATION_ATTEMPT_SHA256=60b3e59528f019269f5b869c2700731ddefcb9b939b2e088374d22ce81b65e33',
        'FAILED_PREPARATION_RESULT_ABSENT','FAILED_PREPARATION_MANIFEST_ABSENT',
        'FAILED_COMPACT_READ_ONLY_DIAGNOSIS_COMPLETE; NO_ALLOCATION_OR_PROVIDER_WRITES')),)),
)
REVIEWED_RETRY='9b326a76ea12a9baa38b5f7bd6fb3a50751904d9'
PRIOR=(*PRIOR,(47440340672,145416126307,REVIEWED_RETRY,WORKFLOW,STEP,MARKERS))
THIRD_BASE='9387c72cfbd5e78488e5f84ac5ded6d23334c99b'
PRIOR=(*PRIOR,
    (47443692603,145427628299,'be1a7b0577c7b8372fc6880e5d54ca8994c6a115',WORKFLOW,STEP,MARKERS),
    (47444948098,145431899060,'b279b7cc55e5a90cea04b70fba7c45b740b80686',
     'andarium-offline-host-manifest-review.yml',
     'Reproduce actual missing fd alias and verify confined manifest stream',
     ('ACTUAL_CHROOT_NO_DEV_FD_MANIFEST_REPRODUCTION_AND_FIX_PASS; NO_PROVIDER_ACCESS',)),
)
EXTRA=(*EXTRA,
    (47445377424,145433369284,THIRD_BASE,
     '.github/workflows/andarium-source-prep-admission-evidence.yml','evidence',
     (('Read authenticated billing breakdown and exact SDK capabilities',
       ('ORIGINAL_FAILED_COMPACT_RECEIPT_AND_TERMINATION_REVERIFIED',
        'FAILED_RETRY_RESULT_ABSENT','FAILED_RETRY_MANIFEST_ABSENT',
        'FAILED_RETRY_TERMINATED=sb-01M91N47TMDDPF12HEHXAZ0N9W STATUS=137',
        'CONSUMED_RETRY_ATTEMPT_SHA256=52fcec8b1e2afa18f44cba4586d3e2711f8506cce5a0a90896808787641060fe',
        'THIRD_ATTEMPT_CONSERVATIVE_EXPOSURE_USD=21.05932453 COMPUTE_RESERVE_USD=1.33603200',
        'BOTH_FAILED_COMPACT_ATTEMPTS_AUTHENTICATED; NO_ALLOCATION_OR_PROVIDER_WRITES')),)),
)
FOURTH_BASE='f060032f1b24297da0046ae1011e08316ff60294'
PRIOR=(*PRIOR,(47446338424,145436641464,'bc70170054b83ffcb434c4c14ad1fba98adb9f7a',WORKFLOW,STEP,MARKERS))
EXTRA=(*EXTRA,
    (47448446553,145443799070,'1124e8c370f5e0c3ddce2baf427b152f3ea3b061',
     '.github/workflows/andarium-offline-host-kernel.yml','kernel',
     (('Actual sealed kernel offline delivery and original dual verification',
       ('ACTUAL_OFFLINE_PINNED_KERNEL_DELIVERY_PASS files=7 bytes=32445860',
        'ACTUAL_ORIGINAL_KERNEL_HANDOFF_PASS mode=prepare',
        'ACTUAL_ORIGINAL_KERNEL_HANDOFF_PASS mode=recovery',
        'ACTUAL_LEGACY_RENAMED_KERNEL_REPRODUCED_AND_REJECTED; NO_PROVIDER_ACCESS')),)),
    (47448446553,145443799455,'1124e8c370f5e0c3ddce2baf427b152f3ea3b061',
     '.github/workflows/andarium-offline-host-kernel.yml','inputs',
     (('Install sealed packages using isolated local-only APT sources and cache',
       ('ACTUAL_OFFLINE_SEALED_HOST_INSTALL_PASS bytes=167168688',)),)),
    (47448940072,145445459424,FOURTH_BASE,
     '.github/workflows/andarium-source-prep-admission-evidence.yml','evidence',
     (('Read authenticated billing breakdown and exact SDK capabilities',
       ('FIRST_TWO_FAILED_COMPACT_RECEIPTS_AND_TERMINATIONS_REVERIFIED',
        'FAILED_THIRD_RESULT_ABSENT','FAILED_THIRD_MANIFEST_ABSENT',
        'FAILED_THIRD_TERMINATED=sb-01M91PBZMH9WXFVP8XZ2VY89HW STATUS=137',
        'CONSUMED_THIRD_ATTEMPT_SHA256=15eebe61d9f7cb8bb0543e3d028730ec071691641c7c0ce31b8bcea149c12293',
        'FOURTH_ATTEMPT_CONSERVATIVE_EXPOSURE_USD=24.16932453 COMPUTE_RESERVE_USD=1.33603200',
        'ALL_THREE_FAILED_COMPACT_ATTEMPTS_AUTHENTICATED; NO_ALLOCATION_OR_PROVIDER_WRITES')),)),
)
FIFTH_BASE='6b83f63464207043aa6b899f90147e16a387f752'
PRIOR=(*PRIOR,(47449943195,145448857482,'e893d6c6e11e5fff4eb7a2a7fd56d062a27a46d4',WORKFLOW,STEP,MARKERS),
    (47452899085,145458957025,'3e3765cfcfbc67e5e0fa2ed8a3f74e107c617012','andarium-large-git-inventory-review.yml',
     'Reproduce oversized actual Git tree and verify bounded offline inventory',
     ('ACTUAL_LARGE_PINNED_TREE_REPORT_PASS bytes=9400000 records=40000 unique=4097',
      'ACTUAL_TREE_STREAM_BOUNDS_MISSING_OBJECT_AND_DEADLINE_PASS; NO_PROVIDER_ACCESS')),
)
EXTRA=(*EXTRA,
    (47453132769,145459742338,FIFTH_BASE,
     '.github/workflows/andarium-source-prep-admission-evidence.yml','evidence',
     (('Read authenticated billing breakdown and exact SDK capabilities',
       ('FIRST_THREE_FAILED_COMPACT_RECEIPTS_AND_TERMINATIONS_REVERIFIED',
        'FAILED_FOURTH_RESULT_ABSENT','FAILED_FOURTH_MANIFEST_ABSENT',
        'FAILED_FOURTH_TERMINATED=sb-01M91QYV3834PRGAEQ162X11A7 STATUS=137',
        'CONSUMED_FOURTH_ATTEMPT_SHA256=8b8e5c687d272d6f3e449f078f3140492fb866f227958b68aac717907106bb63',
        'FIFTH_ATTEMPT_CONSERVATIVE_EXPOSURE_USD=27.54932453 COMPUTE_RESERVE_USD=1.33603200',
        'ALL_FOUR_FAILED_COMPACT_ATTEMPTS_AUTHENTICATED; NO_ALLOCATION_OR_PROVIDER_WRITES')),)),
)
SIXTH_BASE='de04d697605f98e67e3c82a3c71f16dafe1c7281'
PRIOR=(*PRIOR,(47455154981,145466625577,'bf193d7e5d6d6cedf7bc22f0830049544cbd2c81',WORKFLOW,STEP,MARKERS))
EXTRA=(*EXTRA,
    (47458994932,145479549505,'d809a46b178e232095df07bd5740a5f22772b982',
     '.github/workflows/andarium-large-git-inventory-review.yml','review',
     (('Reproduce oversized actual Git tree and verify bounded offline inventory',
       ('ACTUAL_LARGE_PINNED_TREE_REPORT_PASS bytes=9400000 records=40000 unique=4097',
        'ACTUAL_TREE_STREAM_BOUNDS_MISSING_OBJECT_AND_DEADLINE_PASS; NO_PROVIDER_ACCESS')),)),
    (47458994932,145479549087,'d809a46b178e232095df07bd5740a5f22772b982',
     '.github/workflows/andarium-large-git-inventory-review.yml','promisor',
     (('Reproduce exact old Git promisor failure and verify bounded read-only donor delivery',
       ('ACTUAL_LEGACY_PROMISOR_BATCH_FAILURE_REPRODUCED git=2.39.5 exit=128',
        'RETAINED_GIT_BLOB_DELIVERY_PASS path=prebuilts/build-tools objects=1 bytes=32',
        'ACTUAL_LEGACY_PROMISOR_LOCAL_DONOR_DELIVERY_PASS; NO_PROVIDER_ACCESS')),)),
    (47459586965,145481542604,SIXTH_BASE,
     '.github/workflows/andarium-source-prep-admission-evidence.yml','evidence',
     (('Read authenticated billing breakdown and exact SDK capabilities',
       ('FIRST_FOUR_FAILED_COMPACT_RECEIPTS_AND_TERMINATIONS_REVERIFIED',
        'FAILED_FIFTH_RESULT_ABSENT','FAILED_FIFTH_MANIFEST_ABSENT',
        'EXISTING_PRODUCTION_MONTHLY_CAP_USD=30; NO_CAP_CHANGE',
        'SIXTH_PROPOSED_EXPOSURE_EXCEEDS_EXISTING_CAP=TRUE',
        'REVISED_OWNER_CEILING_USD=42.50; PROVIDER_CREDIT_ALLOWANCE_AND_LIMIT_NOT_VERIFIED',
        'FAILED_FIFTH_TERMINATED=sb-01M91TR5A4K9H392VGQQQEWKWG STATUS=137',
        'CONSUMED_FIFTH_ATTEMPT_SHA256=c9ff7307ab562f8834452c3ae558b741d067bc48c65a02fadc17796f0781f999',
        'SIXTH_PROPOSED_CONSERVATIVE_EXPOSURE_USD=30.83932453 COMPUTE_RESERVE_USD=1.33603200',
        'ALL_FIVE_FAILED_COMPACT_ATTEMPTS_AUTHENTICATED; NO_ALLOCATION_OR_PROVIDER_WRITES')),)),
)
# The original sixth candidate failed its provider regression. Only the
# exact tested fixture correction may extend that candidate, and the next
# commit may update this admission contract alone.
SIXTH_UNQUALIFIED_CANDIDATE='99405c9b3a0236fa0aff385f80a5b69c7aa75e03'
SIXTH_PROVIDER_FIX='d31b2bc720cbf31ac2caa0c86a29f48b9b22e923'
EXTRA=(*EXTRA,
    (47460998315,145486228667,SIXTH_PROVIDER_FIX,
     '.github/workflows/andarium-compact-provider.yml','regression',
     (('Protect retained source and exercise compact adapter and actual local mount setup',
       ('COMPACT_AUTHORIZATION_ONLY_COMMIT_AND_ABSOLUTE_CAPS_PASS',
        'COMPACT_ADAPTER_SCOPE_SHARED_CAP_AND_SINGLE_USE_STATE_PASS; RUNTIME_LOCK_PRESERVED',
        'ACTUAL_SINGLE_ROOT_COMPACT_MOUNT_SETUP_PASS; LOCAL_LINUX_ONLY',
        'SHARED_ORIGINAL_PREFLIGHT_AND_EXACT_DONOR_LAYOUT_PASS; DISPATCH_ONLY')),)),
)
DELTA={'M\ttools/modal_compact_completion.py',
       'M\ttools/modal_compact_provider.py',
       'M\ttools/modal_compact_execution.py',
       'M\ttools/modal_compact_launcher.py',
       'M\ttools/modal_compact_acceptance.py',
       'M\ttools/modal_authenticated_recovery.py',
       'M\t.github/workflows/andarium-compact-preparation-once.yml',
       'M\t.github/workflows/andarium-compact-acceptance.yml',
       'M\t.github/workflows/andarium-compact-launcher-review.yml',
       'M\t.github/workflows/andarium-compact-provider.yml',
       'M\t.github/workflows/andarium-compact-acceptance-review.yml',
       'M\t.github/workflows/andarium-readonly-runtime-evidence.yml',
       'M\t.github/workflows/andarium-compact-conditional-admission-review.yml',
       'M\tdocs/MODAL_ANDROID17_READINESS_HANDOFF.md',
       'M\ttools/modal_compact_conditional_admission.py',
       'M\ttools/test_modal_compact_conditional_admission.py',
       'M\ttools/test_modal_compact_provider.py',
       'M\ttools/test_modal_compact_acceptance_adapter.py',
       'M\ttools/test_modal_compact_acceptance.py',
       'M\ttools/test_modal_compact_launcher.py',
       'M\ttools/test_modal_fifth_scale.py'}

# Authenticate original preparation review and exact isolated credit review.
PREVIOUS_SIXTH='a715fbc93a111a9d6cc29b9cc024d74e74990399'
CREDIT_BASE='da19b1b62d9f9f109db203889110d109226682f9'
CREDIT_BRANCH='review/modal-free-credit-feasibility-20261204'
FINAL_WORKFLOW='andarium-credit-final-review.yml'
FINAL_STEP='Test exact credit candidate admission and authenticate preserved review evidence'
FINAL_MARKERS=(MARKERS[0],'PRELAUNCH_SINGLE_PROCESS_AUTHENTICATION_PASS; NO_PROVIDER_ACCESS','CREDIT_TIMING_AFFECTED_REGRESSIONS_PASS; NO_PROVIDER_ACCESS',MARKERS[1])
QUALIFIED_CREDIT_REVIEW='94cb3b20753a58c8fee2d419de87ba2c59df15be'
TIMING_DELTA=["M\t.github/workflows/andarium-credit-final-review.yml","M\tdocs/MODAL_FREE_CREDIT_REVIEW_HANDOFF.md","M\ttools/modal_compact_conditional_admission.py","M\ttools/modal_compact_launcher.py","M\ttools/modal_compact_provider.py","M\ttools/test_modal_compact_conditional_admission.py","M\ttools/test_modal_compact_launcher.py"]
FAILED_CREDIT_REVIEW='0cc2408f954ba4d1092654ab7c1aab5523e85dd6'
CORRECTION_DELTA=["M\t.github/workflows/andarium-credit-final-review.yml","M\t.github/workflows/andarium-credit-fresh-evidence.yml","M\t.github/workflows/andarium-credit-integration-review.yml","M\tdocs/MODAL_FREE_CREDIT_REVIEW_HANDOFF.md","M\ttools/modal_compact_conditional_admission.py","M\ttools/modal_compact_credit_budget.py","M\ttools/modal_source_prep_admission_evidence.py","M\ttools/test_modal_compact_conditional_admission.py","M\ttools/test_modal_compact_credit_budget.py","M\ttools/test_modal_compact_orchestration.py"]
CREDIT_DELTA=["A\t.github/workflows/andarium-credit-integration-review.yml","A\ttools/modal_compact_credit_budget.py","A\ttools/test_modal_compact_credit_budget.py","M\t.github/workflows/andarium-source-prep-admission-evidence.yml","M\ttools/modal_compact_acceptance.py","M\ttools/modal_compact_completion.py","M\ttools/modal_compact_execution.py","M\ttools/modal_compact_launcher.py","M\ttools/modal_compact_provider.py","M\ttools/modal_isolated_prepare.py","M\ttools/modal_source_prep_admission_evidence.py","M\ttools/test_modal_compact_acceptance.py","M\ttools/test_modal_compact_acceptance_adapter.py","M\ttools/test_modal_compact_execution.py","M\ttools/test_modal_compact_launcher.py","M\ttools/test_modal_compact_provider.py"]
FINAL_DELTA=["A\t.github/workflows/andarium-credit-final-review.yml","A\t.github/workflows/andarium-credit-fresh-evidence.yml","A\tdocs/MODAL_FREE_CREDIT_REVIEW_HANDOFF.md","M\ttools/modal_compact_acceptance.py","M\ttools/modal_compact_activation_review.py","M\ttools/modal_compact_conditional_admission.py","M\ttools/modal_source_prep_admission_evidence.py","M\ttools/test_modal_compact_admission_review.py","M\ttools/test_modal_compact_conditional_admission.py","M\ttools/test_modal_compact_exposure.py","M\ttools/test_modal_compact_snapshot.py"]
EXTRA=(*EXTRA,
    (47461141501,145486707191,PREVIOUS_SIXTH,
     '.github/workflows/andarium-compact-conditional-admission-review.yml','review',
     ((STEP,MARKERS),
      ('Verify revised ceiling, preserved receipts and local scale without provider access',
       ('SIXTH_LOCAL_SCALE_AND_PERSISTENCE_PASS; NO_PROVIDER_ACCESS; NOT_ANDROID_PREPARATION',)))),)
CREDIT_EXTRA=(
    (47464040993,145496276314,'be3c76f2045bb2f3562934bda2dff2fb81da4f5f',
     '.github/workflows/andarium-source-prep-admission-evidence.yml','evidence',
     (('Preserve consumed authorization and isolate read-only diagnosis',
       ('FREE_CREDIT_PROSPECTIVE_BOUNDARY_REGRESSION_PASS; NO_PROVIDER_ACCESS',
        'FREE_CREDIT_ATTRIBUTION_BOUNDARY_REGRESSION_PASS; NO_PROVIDER_ACCESS',
        'FREE_CREDIT_RESOURCE_SEPARATION_REGRESSION_PASS; ORIGINAL_GROSS_GUARD_PRESERVED')),
      ('Read authenticated billing breakdown and exact SDK capabilities',
       ('ALL_FIVE_FAILED_COMPACT_ATTEMPTS_AUTHENTICATED; NO_ALLOCATION_OR_PROVIDER_WRITES',
        'RESOURCE_CREDIT_COMPUTE_METER_UPPER=1.17000000',
        'RESOURCE_CREDIT_STORAGE_GROSS=1.64932453',
        'RESOURCE_CREDIT_STORAGE_OFFSET=1.64932453',
        'RESOURCE_CREDIT_HISTORICAL_UNATTRIBUTED_MARGIN=0.02000000',
        'RESOURCE_CREDIT_PROSPECTIVE_COMPUTE_EXPOSURE=29.08068800',
        'RESOURCE_CREDIT_PROSPECTIVE_COMPUTE_ARITHMETIC_PASS=True',
        'RESOURCE_CREDIT_ORIGINAL_GROSS_GUARD_PASS=False',
        'RESOURCE_CREDIT_LAUNCH_AUTHORIZED=False')))),
    (47465131591,145499920835,CREDIT_BASE,
     '.github/workflows/andarium-credit-integration-review.yml','regression',
     (('Protect historical records and keep actual production gate locked',
       ('ISOLATED_CANDIDATE_PRODUCTION_ANCESTRY_LOCK_PASS',)),
      ('Execute exact free-credit and provider adapter regressions with no network',
       ('SOURCE_CREDIT_RESERVATION_SEAL_AND_WORST_CASE_BOUNDARY_PASS',
        'SOURCE_PROVIDER_RECHECK_AND_IMMUTABLE_RECEIPT_CONTRACT_PASS; NO_PROVIDER_ACCESS',
        'COMPACT_AUTHORIZATION_ONLY_COMMIT_AND_ABSOLUTE_CAPS_PASS',
        'COMPACT_ADAPTER_SCOPE_SHARED_CAP_AND_SINGLE_USE_STATE_PASS; RUNTIME_LOCK_PRESERVED',
        'ACTUAL_SINGLE_ROOT_COMPACT_MOUNT_SETUP_PASS; LOCAL_LINUX_ONLY',
        'SHARED_ORIGINAL_PREFLIGHT_AND_EXACT_DONOR_LAYOUT_PASS; DISPATCH_ONLY')),
      ('Exercise guest receipt, launcher phase and independent acceptance',
       ('EXACT_COMPACT_GUEST_SOURCE_REQUEST_RESULT_AND_DEADLINE_PASS; RUNTIME_LOCK_PRESERVED',
        'COMPACT_LOCAL_SINGLE_CREATE_AND_DEADLINE_FAILURE_GATES_PASS',
        'COMPACT_FINAL_DASHBOARD_ATTESTATION_AND_CONSERVATIVE_CAPS_PASS',
        'ALL_FIVE_CONSUMED_COMPACT_GENERATIONS_REJECTED_AT_RECOVERY_BOUNDARY',
        'COMPACT_AUTHENTICATED_PREPARATION_AND_SEPARATE_ACCEPTANCE_RECOVERY_PASS; NO_PROVIDER_ACCESS',
        'COMPACT_READONLY_ACCEPTANCE_ADAPTER_AND_FAILURE_GATES_PASS; NO_PROVIDER_ACCESS',
        'COMPACT_INDEPENDENT_COMPLETION_RECEIPT_TRANSACTION_PASS; FAILURE_PINS_WITHHELD; NO_PROVIDER_ACCESS',
        'SINGLE_VOLUME_CONFIGURATION_AND_ORIGINAL_PREP_DISPATCH_PASS; RUNTIME_FIXTURES_ONLY')))),
)

# Preserve the completed qualified candidate and its authenticated billing
# evidence rather than rerunning unchanged large regression suites.
CREDIT_EXTRA=(*CREDIT_EXTRA,
    (47466422655,145504250002,QUALIFIED_CREDIT_REVIEW,
     '.github/workflows/andarium-credit-final-review.yml','review',
     ((FINAL_STEP,(MARKERS[0],'CREDIT_AFFECTED_REGRESSIONS_PASS; NO_PROVIDER_ACCESS',MARKERS[1])),)),
    (47466422679,145504249333,QUALIFIED_CREDIT_REVIEW,
     '.github/workflows/andarium-credit-fresh-evidence.yml','evidence',
     (('Verify pinned SDK source and exact rate mapping without credentials',
       ('PINNED_MODAL_1_6_4_ACTUAL_RATE_MAPPING_CONTRACT_PASS; NO_PROVIDER_ACCESS',)),
      ('Authenticate existing attempts and fresh production arithmetic without allocation',
       ('ALL_FIVE_FAILED_COMPACT_ATTEMPTS_AUTHENTICATED; NO_ALLOCATION_OR_PROVIDER_WRITES',
        'PRODUCTION_CREDIT_ARITHMETIC_PASS; NO_ALLOCATION_OR_PROVIDER_WRITES',
        'FRESH_OWNER_DASHBOARD_CAPACITY_AND_EXCLUSIVE_AUTHORIZATION_REQUIRED; NO_LAUNCH_AUTHORITY')))),
)

# Exact, independently qualified runtime lineage. Synthetic test receipts
# authenticate the reviewed source improvements, NOT actual preparation,
# checkpoint capacity, owner consent or production recovery.
TIMING_REVIEW='d86e7c59632e257c34ec09f3f1aec6f4b533412e'
RUNTIME_BRANCH='review/modal-runtime-scale-20261204'
RUNTIME_DIAGNOSTIC='c1f0321879d0db03d6a0d9d6ed8f3f3333e8e926'
RUNTIME_GIT='d8d16417c503c7477cd25a2bf661e3b50f8cc5f1'
RUNTIME_LFS_DIAGNOSTIC='c1194c0c5534b4fd3ecf4b1fe8f99b108bf6e518'
RUNTIME_LFS='e284baafcc2f5f7fa4758334d2d7007eb97c6740'
RUNTIME_FINAL_WORKFLOW='andarium-runtime-admission-review.yml'
RUNTIME_FINAL_STEP='Verify exact runtime integration and preserved admission evidence'
RUNTIME_FINAL_MARKERS=(MARKERS[0],'RUNTIME_EXACT_GUEST_SOURCE_BINDING_PASS; NO_PROVIDER_ACCESS',MARKERS[1])
RUNTIME_LINEAGE=(
    (RUNTIME_DIAGNOSTIC,TIMING_REVIEW,('A\t.github/workflows/andarium-runtime-scale-diagnostic.yml','A\ttools/test_modal_runtime_scale_diagnostic.py')),
    (RUNTIME_GIT,RUNTIME_DIAGNOSTIC,('A\t.github/workflows/andarium-runtime-owning-read-review.yml','M\ttools/modal_offline_repo.py','A\ttools/test_modal_runtime_owning_read.py')),
    (RUNTIME_LFS_DIAGNOSTIC,RUNTIME_GIT,('A\t.github/workflows/andarium-runtime-lfs-discovery.yml','A\ttools/test_modal_runtime_lfs_discovery.py')),
    (RUNTIME_LFS,RUNTIME_LFS_DIAGNOSTIC,('A\t.github/workflows/andarium-runtime-lfs-owning-review.yml','M\ttools/modal_offline_repo.py','A\ttools/test_modal_runtime_lfs_owning.py')),
)
RUNTIME_INTEGRATION_DELTA=["A\t.github/workflows/andarium-runtime-admission-review.yml","M\tdocs/MODAL_FREE_CREDIT_REVIEW_HANDOFF.md","M\ttools/modal_compact_acceptance.py","M\ttools/modal_compact_activation_review.py","M\ttools/modal_compact_conditional_admission.py","M\ttools/test_modal_compact_conditional_admission.py"]
CREDIT_EXTRA=(*CREDIT_EXTRA,
    (47471440336,145520693965,TIMING_REVIEW,
     '.github/workflows/andarium-credit-final-review.yml','review',
     ((FINAL_STEP,FINAL_MARKERS),)),)
RUNTIME_EXTRA=(
    (47472886525,145525410343,RUNTIME_DIAGNOSTIC,
     '.github/workflows/andarium-runtime-scale-diagnostic.yml','diagnostic',
     (('Measure actual unchanged Git and LFS source at full synthetic project count',
       ('RUNTIME_SCALE_INVENTORY_SERIAL elapsed_seconds=23.484427',
        'RUNTIME_SCALE_INVENTORY_FOUR_READERS elapsed_seconds=8.280578',
        'RUNTIME_SCALE_INVENTORY_EQUIVALENT projects=1239 blob_entries=39656 serial_over_parallel=2.8361',
        'RUNTIME_SCALE_CLEANLINESS_SERIAL elapsed_seconds=4.483576',
        'RUNTIME_SCALE_CLEANLINESS_FOUR_READERS elapsed_seconds=1.445694',
        'RUNTIME_SCALE_CLEANLINESS_EQUIVALENT projects=1239 serial_over_parallel=3.1013',
        'RUNTIME_SCALE_ALL_PROJECT_LFS_SCAN elapsed_seconds=40.887754',
        'RUNTIME_SCALE_DIRTY_TAIL_REJECTED; NO_PROVIDER_ACCESS',
        'RUNTIME_SCALE_INCOMPRESSIBLE_225MIB_REJECTED_BEFORE_PUBLICATION elapsed_seconds=4.773',
        'RUNTIME_PROJECT_COUNT_DIAGNOSTIC_PASS; SYNTHETIC_LOCAL_ONLY; NOT_ANDROID_PREPARATION_OR_LAUNCH_AUTHORITY')),)),
    (47473297769,145526753081,RUNTIME_GIT,
     '.github/workflows/andarium-runtime-owning-read-review.yml','review',
     (('Execute owning source full-count and failure regression without network',
       ('OWNING_BOUNDED_READ_BARRIER_SERIAL_DELIVERY_AGGREGATE_CAP_AND_DEADLINE_PASS; NO_PROVIDER_ACCESS',
        'RUNTIME_SCALE_OWNING_INVENTORY elapsed_seconds=7.639624',
        'RUNTIME_SCALE_OWNING_CLEANLINESS elapsed_seconds=1.662831',
        'OWNING_1239_PROJECT_INVENTORY_CLEANLINESS_AND_ACTUAL_MISSING_OBJECT_PASS; NO_PROVIDER_ACCESS',
        'OWNING_OFFLINE_GIT_PARALLEL_READ_QUALIFICATION_PASS; SYNTHETIC_LOCAL_ONLY; NOT_ANDROID_PREPARATION')),)),
    (47473752738,145528216591,RUNTIME_LFS_DIAGNOSTIC,
     '.github/workflows/andarium-runtime-lfs-discovery.yml','diagnostic',
     (('Compare actual LFS read-only discovery without network',
       ('RUNTIME_SCALE_LFS_DISCOVERY_SERIAL elapsed_seconds=28.159676',
        'RUNTIME_SCALE_LFS_DISCOVERY_FOUR_READERS elapsed_seconds=10.678087',
        'LFS_DISCOVERY_EQUIVALENT projects=1239 pointers=4 bytes=262144 serial_over_parallel=2.6371',
        'LFS_DISCOVERY_LOCAL_DIAGNOSTIC_PASS; NO_PROVIDER_ACCESS; NOT_ANDROID_PREPARATION')),)),
    (47474025158,145529098808,RUNTIME_LFS,
     '.github/workflows/andarium-runtime-lfs-owning-review.yml','review',
     (('Execute actual owning LFS source and negative cases without network',
       ('OWNING_LFS_READ_BARRIER_SERIAL_MATERIALIZATION_ACCOUNTING_AND_DEADLINE_PASS; NO_PROVIDER_ACCESS',
        'RUNTIME_SCALE_OWNING_FULL_LFS elapsed_seconds=20.964380',
        'OWNING_LFS_1239_PROJECTS_POINTER_RESTORE_AND_REAL_HASH_REJECTION_PASS; NO_PROVIDER_ACCESS',
        'OWNING_LFS_PARALLEL_DISCOVERY_QUALIFICATION_PASS; SYNTHETIC_LOCAL_ONLY; NOT_ANDROID_PREPARATION')),)),
)

def authenticate_retry_evidence(deadline,fetch):
    from modal_compact_acceptance import RunEvidence
    # Authenticate every job in a multi-job run as one exact inventory.
    # A successful kernel job cannot substitute for the sealed host job.
    groups={}
    for branch,contracts in ((BRANCH,EXTRA),(CREDIT_BRANCH,CREDIT_EXTRA),(RUNTIME_BRANCH,RUNTIME_EXTRA)):
        for spec in contracts:
            groups.setdefault((branch,spec[0]),[]).append(spec)
    for (branch,rid),specs in groups.items():
        _,_,source,wf,_,_=specs[0]
        names={spec[4] for spec in specs}
        if len(names)!=len(specs) or any(spec[2:4]!=(source,wf) for spec in specs):
            raise ValueError('ambiguous retry prerequisite contract')
        run=RunEvidence(rid,source,wf,names,deadline,fetch,branch=branch)
        for _,jid,_,_,name,steps in specs:
            if run.jobs[name]['id']!=jid:
                raise ValueError('retry prerequisite job identity differs')
            for step,markers in steps:
                prefixes=tuple(m.split('=',1)[0] for m in markers)
                rows,_=run.markers(name,step,prefixes,181)
                if tuple(rows)!=markers:
                    raise ValueError('retry prerequisite receipt differs')
        run.meta()

def sha(value):
    return isinstance(value,str) and re.fullmatch(r'[0-9a-f]{40}',value) is not None

def previous_candidate(root,source):
    def exact_parent(commit,parent):
        return git(root,'rev-list','--parents','-n','1',commit).decode().split()==[commit,parent]
    def changes_at(commit):
        return git(root,'diff-tree','--no-commit-id','--name-status','--no-renames','-r',commit).decode().splitlines()
    if not sha(source) or not exact_parent(source,SIXTH_PROVIDER_FIX):
        raise ValueError('activation candidate is not the exact reviewed correction successor')
    if not exact_parent(SIXTH_PROVIDER_FIX,SIXTH_UNQUALIFIED_CANDIDATE) or not exact_parent(SIXTH_UNQUALIFIED_CANDIDATE,SIXTH_BASE):
        raise ValueError('sixth reviewed correction ancestry differs')
    original=changes_at(SIXTH_UNQUALIFIED_CANDIDATE)
    if set(original)!=DELTA or len(original)!=len(DELTA):
        raise ValueError('original activation candidate contains unrelated changes')
    if changes_at(SIXTH_PROVIDER_FIX)!=['M\ttools/test_modal_compact_provider.py'] or changes_at(source)!=['M\ttools/modal_compact_conditional_admission.py']:
        raise ValueError('activation correction contains unrelated changes')
    verify_consumed_source(root,source)

def qualified_credit_candidate(root,source):
    previous_candidate(root,PREVIOUS_SIXTH)
    if not sha(source) or git(root,'rev-list','--parents','-n','1',source).decode().split()!=[source,FAILED_CREDIT_REVIEW]:
        raise ValueError('candidate is not the exact rate and cleanup correction successor')
    if git(root,'rev-list','--parents','-n','1',FAILED_CREDIT_REVIEW).decode().split()!=[FAILED_CREDIT_REVIEW,CREDIT_BASE]:
        raise ValueError('failed review ancestry differs')
    git(root,'merge-base','--is-ancestor',PREVIOUS_SIXTH,CREDIT_BASE)
    base_delta=git(root,'diff','--name-status','--no-renames',PREVIOUS_SIXTH,CREDIT_BASE).decode().splitlines()
    final_delta=git(root,'diff-tree','--no-commit-id','--name-status','--no-renames','-r',FAILED_CREDIT_REVIEW).decode().splitlines()
    correction_delta=git(root,'diff-tree','--no-commit-id','--name-status','--no-renames','-r',source).decode().splitlines()
    if sorted(base_delta)!=sorted(CREDIT_DELTA) or sorted(final_delta)!=sorted(FINAL_DELTA) or sorted(correction_delta)!=sorted(CORRECTION_DELTA):
        raise ValueError('credit candidate contains unreviewed paths')
    verify_consumed_source(root,source)

def timing_candidate(root,source):
    qualified_credit_candidate(root,QUALIFIED_CREDIT_REVIEW)
    if not sha(source) or git(root,'rev-list','--parents','-n','1',source).decode().split()!=[source,QUALIFIED_CREDIT_REVIEW]:
        raise ValueError('candidate is not the exact timing correction successor')
    delta=git(root,'diff-tree','--no-commit-id','--name-status','--no-renames','-r',source).decode().splitlines()
    if sorted(delta)!=sorted(TIMING_DELTA):
        raise ValueError('timing correction contains unreviewed paths')
    verify_consumed_source(root,source)

def runtime_candidate(root,source):
    timing_candidate(root,TIMING_REVIEW)
    def exact_delta(commit,parent,allowed):
        if not sha(commit) or git(root,'rev-list','--parents','-n','1',commit).decode().split()!=[commit,parent]:
            raise ValueError('runtime candidate ancestry differs')
        actual=git(root,'diff-tree','--no-commit-id','--name-status','--no-renames','-r',commit).decode().splitlines()
        if sorted(actual)!=sorted(allowed):
            raise ValueError('runtime candidate contains unreviewed paths')
    for commit,parent,allowed in RUNTIME_LINEAGE:
        exact_delta(commit,parent,allowed)
    exact_delta(source,RUNTIME_LFS,RUNTIME_INTEGRATION_DELTA)
    # Exact owning source bytes already exercised in workflow 47474025158.
    for path in ('tools/modal_offline_repo.py','tools/modal_compact_layer.py'):
        if git(root,'show',source+':'+path)!=git(root,'show',RUNTIME_LFS+':'+path):
            raise ValueError('qualified runtime source differs: '+path)
    verify_consumed_source(root,source)

# The original runtime review remains an independently authenticated prerequisite.
from modal_promotion_guard import (RUNTIME as QUALIFIED_RUNTIME,REVIEW_BRANCH as PROMOTION_BRANCH,
    WORKFLOW as PROMOTION_WORKFLOW,STEP as PROMOTION_STEP,MARKERS as PROMOTION_MARKERS,
    validate_candidate as validate_promotion_candidate)
RUNTIME_REVIEW_SPEC=(47484538560,145563018669,QUALIFIED_RUNTIME,
    RUNTIME_FINAL_WORKFLOW,RUNTIME_FINAL_STEP,RUNTIME_FINAL_MARKERS)

from modal_promotion_queue import (PROMOTED,QUEUE_BRANCH,WORKFLOW as QUEUE_WORKFLOW,
    STEP as QUEUE_STEP,MARKERS as QUEUE_MARKERS,ORIGINAL_REVIEW,
    candidate as queue_candidate,authenticate_queue)

def candidate(root,source):
    runtime_candidate(root,QUALIFIED_RUNTIME)
    queue_candidate(root,source)
    verify_consumed_source(root,source)

def strict_json(raw):
    # JSON's default last-key-wins behavior is unsuitable for an immutable
    # decision or capacity reservation. Reject ambiguity at every depth.
    def pairs(items):
        out={}
        for key,value in items:
            if key in out:
                raise ValueError('duplicate key in owner record: '+key)
            out[key]=value
        return out
    def nonfinite(value):
        raise ValueError('nonfinite value in owner record: '+value)
    return json.loads(raw,object_pairs_hook=pairs,parse_constant=nonfinite)

def clean(root):
    if git(root,'status','--porcelain','--untracked-files=all'):
        raise ValueError('conditional admission checkout is not clean')
    for name in ('docs/modal-preparation-next-authorization.json','docs/modal-compact-final-dashboard.json','docs/modal-compact-retry-final-dashboard.json','docs/modal-compact-third-final-dashboard.json','docs/modal-compact-fourth-final-dashboard.json','docs/modal-compact-fifth-final-dashboard.json','docs/modal-compact-sixth-final-dashboard.json'):
        path=root/name
        if path.exists() or path.is_symlink():
            raise ValueError('competing authorization or premature acceptance')

def decision(root,parent):
    path=root/DECISION
    if path.is_symlink() or not path.is_file() or path.resolve(strict=True)!=path or not 0<path.stat().st_size<=4096:
        raise ValueError('separate owner activation decision required')
    raw=path.read_bytes()
    d=strict_json(raw)
    keys={'schema','reviewed_candidate','review_run_id','review_job_id','production_activation_approved',
          'exclusive_workspace','egress_metric'}
    if not isinstance(d,dict) or set(d)!=keys or type(d['schema']) is not int or d['schema']!=1 or \
       d['production_activation_approved'] is not True or d['exclusive_workspace'] is not True or \
       d['egress_metric']!=EGRESS_METRIC or not sha(d['reviewed_candidate']) or \
       any(type(d[k]) is not int or d[k]<=0 for k in ('review_run_id','review_job_id')):
        raise ValueError('explicit reviewed owner activation and exclusive workspace required')
    source=d['reviewed_candidate']
    candidate(root,source)
    if git(root,'rev-list','--parents','-n','1',parent).decode().split()!=[parent,source] or \
       git(root,'diff-tree','--no-commit-id','--name-status','--no-renames','-r',parent).decode().splitlines()!=['A\t'+DECISION] or \
       git(root,'show',parent+':'+DECISION)!=raw:
        raise ValueError('activation decision must be sole addition to independently reviewed candidate')
    return d,raw

def identity(root,env,*,fetch=None):
    """Read exact immutable owner records and authenticated current dispatch."""
    from modal_compact_launcher import dispatch,github_json
    root=Path(root).resolve(strict=True)
    clean(root)
    current,parent,changes=push_delta(root,env)
    from modal_sixth_rejected_submission import authorization_path,CORRECTION,ACTIVATION
    selected=authorization_path(root,current,parent,changes)
    if changes!=('A\t'+selected,):
        raise ValueError('sole preparation authorization addition required')
    decision_parent=ACTIVATION if selected==CORRECTION else parent
    if env.get('GITHUB_ACTOR')!=OWNER or env.get('GITHUB_TRIGGERING_ACTOR')!=OWNER:
        raise ValueError('owner-account first push required')
    event=strict_json(Path(env['GITHUB_EVENT_PATH']).read_bytes())
    if event.get('sender',{}).get('login')!=OWNER:
        raise ValueError('owner-account push sender required')
    d,raw=decision(root,decision_parent)
    doc,plan,source=reviewed_approval(root,env)
    approval=git(root,'show',current+':'+selected)
    if strict_json(approval)!=doc:
        raise ValueError('owner authorization decoding differs')
    if source!=current or doc['reviewed_source']!=parent:
        raise ValueError('authorization not bound to activation decision')
    remote=github_json if fetch is None else fetch
    def owner_fetch(path):
        data=remote(path)
        if '/actions/workflows/' in path:
            rows=data.get('workflow_runs')
            if not isinstance(rows,list) or len(rows)!=1 or any(
                    rows[0].get(k,{}).get('login')!=OWNER for k in ('actor','triggering_actor')):
                raise ValueError('authenticated preparation owner-account run required')
        return data
    if dispatch(root,env,fetch=owner_fetch)!=current:
        raise ValueError('preparation dispatch differs')
    proof={'authorization_sha':current,'decision_sha':decision_parent,
           'candidate_sha':d['reviewed_candidate'],
           'authorization_sha256':hashlib.sha256(approval).hexdigest(),
           'decision_sha256':hashlib.sha256(raw).hexdigest(),
           'run_id':env['GITHUB_RUN_ID']}
    return proof,d,doc,plan

def fresh_window(doc,plan):
    from modal_compact_launcher import validate_time
    start=monotonic()
    now=datetime.now(timezone.utc)
    dash=doc['dashboard']
    check_sixth_dashboard(dash)
    duration=authorized_duration(dash,now)
    window=make_window(dash,now,now+timedelta(seconds=duration))
    admit(plan,window,start+duration,fresh=True)
    validate_time(SimpleNamespace(deadline=start+duration,duration=duration))

def conditional_admission(root,env,*,fetch=None,fetch_evidence=github_read):
    """Authenticate before SDK import. No claim, provider calls or recovery pins.

    Owner-account identity is not proof of human consent. Never manufacture
    a decision or authorization based on passing source tests.
    """
    proof,d,doc,plan=identity(root,env,fetch=fetch)
    deadline=monotonic()+100
    for spec in PRIOR:
        authenticate_review(spec,deadline,fetch=fetch_evidence)
    authenticate_retry_evidence(deadline,fetch_evidence)
    authenticate_review(RUNTIME_REVIEW_SPEC,deadline,fetch=fetch_evidence,branch=RUNTIME_BRANCH)
    authenticate_review(ORIGINAL_REVIEW,deadline,fetch=fetch_evidence,branch=PROMOTION_BRANCH)
    authenticate_queue(d['review_run_id'],d['review_job_id'],d['reviewed_candidate'],deadline,fetch=fetch_evidence)
    from modal_sixth_rejected_submission import ACTIVATION,authenticate_successor
    if doc['reviewed_source']!=proof['decision_sha']:
        if proof['decision_sha']!=ACTIVATION:raise ValueError('unexpected correction activation')
        # The exact isolated source review authenticated the immutable
        # rejected route, including the skipped provider job. The existing
        # pre-claim generation-absence and five-attempt checks remain mandatory.
        authenticate_successor(doc['reviewed_source'],deadline,fetch=fetch_evidence)
    if identity(root,env,fetch=fetch)!=(proof,d,doc,plan):
        raise ValueError('conditional admission evidence changed during review')
    fresh_window(doc,plan)
    return proof

def recheck_admission(root,env,proof,*,fresh,fetch=None):
    """Rebind the controller's already-authenticated identity; no renewal.

    Only the transaction uses this after its full authentication. The
    immutable transaction clock still owns expiry, including after create.
    """
    actual,_,doc,plan=identity(root,env,fetch=fetch)
    if actual!=proof:
        raise ValueError('authenticated activation identity changed')
    if fresh:
        fresh_window(doc,plan)
    return actual

def historical(root):
    candidate(root,git(root,'rev-parse','HEAD').decode().strip())
    # A passing fixture run cannot itself authorize production, nor can the
    # failed original candidate be revived by an owner decision.
    for rejected in (SIXTH_UNQUALIFIED_CANDIDATE,SIXTH_PROVIDER_FIX,PREVIOUS_SIXTH,CREDIT_BASE,FAILED_CREDIT_REVIEW,QUALIFIED_CREDIT_REVIEW,TIMING_REVIEW,RUNTIME_DIAGNOSTIC,RUNTIME_GIT,RUNTIME_LFS_DIAGNOSTIC,RUNTIME_LFS):
        try:
            candidate(root,rejected)
        except ValueError:pass
        else:raise ValueError('unqualified predecessor unexpectedly admitted')
    clean(root)
    for name in (DECISION,APPROVAL):
        p=root/name
        if p.exists() or p.is_symlink():
            raise ValueError('source-only review cannot contain activation or preparation authorization')
    from modal_compact_provider import require_runtime_qualification
    from modal_compact_activation_review import LOCK
    try:
        require_runtime_qualification()
    except ValueError as e:
        if str(e)!=LOCK:raise
    else:raise ValueError('unconditional access unexpectedly allowed')
    try:
        require_runtime_qualification(root,os.environ)
    except ValueError:pass
    else:raise ValueError('production access without owner records')
    deadline=monotonic()+100
    for spec in PRIOR:
        authenticate_review(spec,deadline)
    authenticate_retry_evidence(deadline,github_read)
    authenticate_review(RUNTIME_REVIEW_SPEC,deadline,branch=RUNTIME_BRANCH)
    print(MARKERS[1],flush=True)

if __name__=='__main__':
    import sys
    if sys.argv[1:]!=['--historical']:raise SystemExit('explicit historical review required')
    historical(Path(__file__).resolve().parent.parent)
