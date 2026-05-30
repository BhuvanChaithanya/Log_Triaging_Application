import json
import random
import uuid
from datetime import datetime, timedelta
from pathlib import Path

# ── Runbooks ──────────────────────────────────────────────────────────────────

RUNBOOKS = [
    # policy-service
    {
        "id": "RB-001",
        "title": "policy-service: DB Connection Pool Exhausted",
        "service": "policy-service",
        "error_type": "DatabaseConnectionPoolExhausted",
        "severity": "CRITICAL",
        "description": "The policy service has consumed all available database connections. This typically occurs during peak quoting hours or after a slow-query cascade leaves connections unreleased.",
        "symptoms": ["connection pool exhausted", "HikariPool timeout", "Unable to acquire connection", "pool size"],
        "resolution_steps": [
            "1. Check active DB connections: SELECT count(*) FROM pg_stat_activity WHERE datname='policydb';",
            "2. Kill idle connections older than 10 min if count > 80.",
            "3. Restart the policy-service pod: kubectl rollout restart deploy/policy-service",
            "4. If recurring, increase pool size in config: db.pool.max=50",
        ],
        "escalate_if": "Pool exhaustion recurs within 30 minutes or DB CPU > 90%.",
        "tags": ["database", "connection-pool", "policy"],
    },
    {
        "id": "RB-002",
        "title": "policy-service: Pydantic Validation Error on Policy Create",
        "service": "policy-service",
        "error_type": "PydanticValidationError",
        "severity": "ERROR",
        "description": "A policy creation request failed schema validation. Usually caused by a client sending an unexpected payload shape or a missing required field.",
        "symptoms": ["ValidationError", "pydantic", "field required", "policy_create"],
        "resolution_steps": [
            "1. Inspect the request payload in the log context.",
            "2. Identify the missing or malformed field.",
            "3. Check whether a client SDK version mismatch caused the schema drift.",
            "4. Return 422 to the caller; no action needed on the service side.",
        ],
        "escalate_if": "Validation errors spike > 50/min, suggesting a broken client deployment.",
        "tags": ["validation", "pydantic", "policy"],
    },
    {
        "id": "RB-003",
        "title": "policy-service: 500 on Renewal Endpoint",
        "service": "policy-service",
        "error_type": "RenewalEndpoint500",
        "severity": "ERROR",
        "description": "The /policies/{id}/renew endpoint returned an unhandled 500. Commonly caused by a null premium recalculation result when actuarial data is stale.",
        "symptoms": ["500", "/renew", "renewal", "NullPointerException", "unhandled exception"],
        "resolution_steps": [
            "1. Pull the full stack trace from the log.",
            "2. Check if actuarial-data-service is healthy.",
            "3. Retry the renewal manually after confirming upstream health.",
            "4. If stack trace points to premium calc, roll back last pricing-service deploy.",
        ],
        "escalate_if": "More than 5 renewals fail for different policy IDs.",
        "tags": ["500", "renewal", "policy"],
    },
    # claims-service
    {
        "id": "RB-004",
        "title": "claims-service: DB Query Timeout on Claims Search",
        "service": "claims-service",
        "error_type": "DatabaseQueryTimeout",
        "severity": "ERROR",
        "description": "A claims search query exceeded the 30-second timeout. Often caused by a missing index on the claims_index table or an unbounded date range in the query.",
        "symptoms": ["Query execution timeout", "30000ms", "claims_index", "slow query"],
        "resolution_steps": [
            "1. Run EXPLAIN ANALYZE on the offending query (found in log context).",
            "2. Check for missing index: \\d claims_index",
            "3. Add index if missing: CREATE INDEX CONCURRENTLY idx_claims_date ON claims_index(created_at);",
            "4. Rerun the search after index build completes.",
        ],
        "escalate_if": "Query timeouts persist after index is confirmed present.",
        "tags": ["database", "timeout", "claims"],
    },
    {
        "id": "RB-005",
        "title": "claims-service: Pydantic Validation Error on Claim Submit",
        "service": "claims-service",
        "error_type": "PydanticValidationError",
        "severity": "ERROR",
        "description": "A claim submission failed schema validation, usually due to an invalid claim_type enum value or missing incident_date.",
        "symptoms": ["ValidationError", "claim_submit", "pydantic", "incident_date", "claim_type"],
        "resolution_steps": [
            "1. Log the rejected payload.",
            "2. Identify the invalid field.",
            "3. Return 422 with a descriptive error message to the caller.",
            "4. Notify the client team if this is a recurring issue.",
        ],
        "escalate_if": "Same validation error appears from multiple distinct clients.",
        "tags": ["validation", "pydantic", "claims"],
    },
    {
        "id": "RB-006",
        "title": "claims-service: 500 on Status Update",
        "service": "claims-service",
        "error_type": "StatusUpdateEndpoint500",
        "severity": "ERROR",
        "description": "The claim status update endpoint threw an unhandled exception, often due to an invalid state transition (e.g., CLOSED → OPEN).",
        "symptoms": ["500", "status_update", "InvalidStateTransition", "claim status"],
        "resolution_steps": [
            "1. Check the current claim status in the DB.",
            "2. Verify the requested transition is valid per the state machine.",
            "3. Correct the state if corrupted, or reject the transition with 409.",
            "4. Add guard clause in code if transition was not handled.",
        ],
        "escalate_if": "Multiple claims are in an inconsistent state.",
        "tags": ["500", "state-machine", "claims"],
    },
    # underwriting-service
    {
        "id": "RB-007",
        "title": "underwriting-service: Credit Bureau Vendor Timeout",
        "service": "underwriting-service",
        "error_type": "CreditBureauTimeout",
        "severity": "ERROR",
        "description": "The credit bureau API did not respond within the configured timeout. This is usually a transient vendor issue.",
        "symptoms": ["credit bureau", "timeout", "ReadTimeout", "Experian", "vendor"],
        "resolution_steps": [
            "1. Check credit bureau status page.",
            "2. Retry once automatically (already configured).",
            "3. If retries exhausted, queue the underwriting request for reprocessing.",
            "4. Alert the vendor account manager if outage exceeds 15 minutes.",
        ],
        "escalate_if": "Credit bureau is unreachable for > 15 minutes.",
        "tags": ["vendor", "timeout", "underwriting", "credit-bureau"],
    },
    {
        "id": "RB-008",
        "title": "underwriting-service: Risk Score Calculation 500",
        "service": "underwriting-service",
        "error_type": "RiskScoreCalculation500",
        "severity": "CRITICAL",
        "description": "The risk scoring engine returned a 500, blocking policy underwriting. Often caused by a missing input feature for the ML model.",
        "symptoms": ["risk_score", "500", "scoring engine", "feature missing", "model input"],
        "resolution_steps": [
            "1. Inspect the feature vector logged before the call.",
            "2. Identify the null or missing feature.",
            "3. Check if the data pipeline feeding the feature store is healthy.",
            "4. Use fallback rule-based scorer if ML scorer is down > 5 min.",
        ],
        "escalate_if": "Fallback scorer is also failing or risk scores are systematically wrong.",
        "tags": ["risk-score", "ml", "underwriting"],
    },
    {
        "id": "RB-009",
        "title": "underwriting-service: Pydantic Validation on Risk Profile",
        "service": "underwriting-service",
        "error_type": "PydanticValidationError",
        "severity": "ERROR",
        "description": "Risk profile submission failed validation, typically due to an out-of-range credit score or missing address fields.",
        "symptoms": ["ValidationError", "risk_profile", "pydantic", "credit_score", "address"],
        "resolution_steps": [
            "1. Log the offending payload.",
            "2. Return 422 with field-level error details.",
            "3. Notify the upstream service if the bad data is systemic.",
        ],
        "escalate_if": "Risk profile validation failures spike > 20/min.",
        "tags": ["validation", "pydantic", "underwriting"],
    },
    # payment-service
    {
        "id": "RB-010",
        "title": "payment-service: Payment Gateway Vendor Failure",
        "service": "payment-service",
        "error_type": "PaymentGatewayFailure",
        "severity": "CRITICAL",
        "description": "The payment gateway (Stripe/Braintree) returned a non-retriable error. Payments are blocked until the vendor issue is resolved.",
        "symptoms": ["gateway failure", "payment gateway", "Stripe", "Braintree", "charge failed"],
        "resolution_steps": [
            "1. Check the gateway's status dashboard.",
            "2. Do NOT retry failed payments automatically — risk of double charge.",
            "3. Queue all failed payments in payment_retry_queue table.",
            "4. Notify finance team and customers after 15 minutes of outage.",
        ],
        "escalate_if": "Gateway is down for > 10 minutes or any payment is double-charged.",
        "tags": ["payment", "vendor", "gateway", "critical"],
    },
    {
        "id": "RB-011",
        "title": "payment-service: DB Deadlock on Payment Record",
        "service": "payment-service",
        "error_type": "DatabaseDeadlock",
        "severity": "ERROR",
        "description": "A deadlock was detected while writing a payment record, usually caused by concurrent updates to the same payment row.",
        "symptoms": ["deadlock", "deadlock detected", "concurrent update", "payment record"],
        "resolution_steps": [
            "1. The transaction was automatically rolled back; retry is safe.",
            "2. Check for long-running transactions: SELECT * FROM pg_locks WHERE NOT granted;",
            "3. Review the payment write path for unnecessary row-level locks.",
            "4. Add retry logic with exponential backoff if not already present.",
        ],
        "escalate_if": "Deadlocks occur more than 10 times per minute.",
        "tags": ["database", "deadlock", "payment"],
    },
    {
        "id": "RB-012",
        "title": "payment-service: Pydantic Validation on Payment Request",
        "service": "payment-service",
        "error_type": "PydanticValidationError",
        "severity": "ERROR",
        "description": "Payment request validation failed, commonly due to an invalid currency code or negative amount.",
        "symptoms": ["ValidationError", "payment_request", "pydantic", "amount", "currency"],
        "resolution_steps": [
            "1. Inspect the rejected payload.",
            "2. Return 422 with the specific field error.",
            "3. Ensure the calling service validates currency codes against ISO 4217.",
        ],
        "escalate_if": "Payment validation errors appear from the internal billing service (not external clients).",
        "tags": ["validation", "pydantic", "payment"],
    },
    # vendor-integration-service
    {
        "id": "RB-013",
        "title": "vendor-integration-service: Credit Bureau 503",
        "service": "vendor-integration-service",
        "error_type": "CreditBureau503",
        "severity": "ERROR",
        "description": "The credit bureau endpoint returned a 503 Service Unavailable, indicating the vendor is temporarily overloaded.",
        "symptoms": ["503", "credit bureau", "Service Unavailable", "vendor"],
        "resolution_steps": [
            "1. Check vendor status page.",
            "2. Back off for 60 seconds and retry.",
            "3. If persistent, switch to backup credit bureau endpoint.",
            "4. Log all affected request IDs for batch reprocessing.",
        ],
        "escalate_if": "503s persist for > 20 minutes or backup endpoint also fails.",
        "tags": ["vendor", "503", "credit-bureau"],
    },
    {
        "id": "RB-014",
        "title": "vendor-integration-service: Fraud Detection Timeout",
        "service": "vendor-integration-service",
        "error_type": "FraudDetectionTimeout",
        "severity": "ERROR",
        "description": "The third-party fraud detection API timed out. Policies requiring fraud checks are queued pending vendor recovery.",
        "symptoms": ["fraud detection", "timeout", "FraudAPI", "ReadTimeout"],
        "resolution_steps": [
            "1. Check fraud detection vendor status.",
            "2. Retry up to 3 times with 5-second backoff.",
            "3. If all retries fail, flag policy for manual fraud review queue.",
            "4. Notify compliance team if > 50 policies are queued.",
        ],
        "escalate_if": "Manual review queue exceeds 100 policies.",
        "tags": ["vendor", "fraud", "timeout"],
    },
    {
        "id": "RB-015",
        "title": "vendor-integration-service: Vendor Rate Limit Exceeded",
        "service": "vendor-integration-service",
        "error_type": "VendorRateLimitExceeded",
        "severity": "WARNING",
        "description": "API calls to a third-party vendor exceeded the agreed rate limit, resulting in 429 responses.",
        "symptoms": ["429", "rate limit", "Too Many Requests", "throttle"],
        "resolution_steps": [
            "1. Identify which vendor is rate-limiting (check log context).",
            "2. Reduce call frequency by enabling the request queue throttle.",
            "3. Contact vendor to increase rate limit if business volume justifies it.",
        ],
        "escalate_if": "Rate limiting is blocking SLA-critical workflows.",
        "tags": ["vendor", "rate-limit", "429"],
    },
    # auth-service
    {
        "id": "RB-016",
        "title": "auth-service: JWT Validation 500",
        "service": "auth-service",
        "error_type": "JWTValidation500",
        "severity": "CRITICAL",
        "description": "JWT validation threw an unhandled exception, causing auth failures across all downstream services.",
        "symptoms": ["JWT", "jwt validation", "500", "auth", "token validation failed"],
        "resolution_steps": [
            "1. Check if the JWT signing key was recently rotated.",
            "2. Verify the JWKS endpoint is reachable.",
            "3. Restart auth-service if key rotation caused a stale cache.",
            "4. Roll back key rotation if restart does not resolve.",
        ],
        "escalate_if": "Auth failures are blocking all user logins.",
        "tags": ["auth", "jwt", "500", "critical"],
    },
    {
        "id": "RB-017",
        "title": "auth-service: DB Connection Failure on Login",
        "service": "auth-service",
        "error_type": "DatabaseConnectionFailure",
        "severity": "CRITICAL",
        "description": "The auth service cannot connect to the user database, blocking all logins.",
        "symptoms": ["db connection", "login", "connection refused", "authdb", "OperationalError"],
        "resolution_steps": [
            "1. Check DB pod status: kubectl get pods -n db",
            "2. Check DB logs for crash or OOM.",
            "3. Restart DB if pod is in CrashLoopBackOff.",
            "4. Failover to read replica if primary is unrecoverable.",
        ],
        "escalate_if": "DB is down for > 5 minutes.",
        "tags": ["auth", "database", "connection", "critical"],
    },
    {
        "id": "RB-018",
        "title": "auth-service: Redis Cache Connection Failure",
        "service": "auth-service",
        "error_type": "RedisCacheConnectionFailure",
        "severity": "ERROR",
        "description": "The auth service cannot reach Redis, causing session lookups to fall back to the DB and increasing latency.",
        "symptoms": ["Redis", "cache connection", "ConnectionError", "redis", "session"],
        "resolution_steps": [
            "1. Check Redis pod: kubectl get pods -n cache",
            "2. Restart Redis if it's in a bad state.",
            "3. Session validation will fall back to DB automatically.",
            "4. Monitor DB load — may need to scale up during Redis recovery.",
        ],
        "escalate_if": "DB load exceeds 80% due to Redis fallback traffic.",
        "tags": ["auth", "redis", "cache"],
    },
    # notification-service
    {
        "id": "RB-019",
        "title": "notification-service: Email Vendor Failure",
        "service": "notification-service",
        "error_type": "EmailVendorFailure",
        "severity": "ERROR",
        "description": "The email delivery vendor (SendGrid/SES) returned an error, causing notification emails to fail.",
        "symptoms": ["email vendor", "SendGrid", "SES", "email delivery", "SMTP error"],
        "resolution_steps": [
            "1. Check vendor status page.",
            "2. Retry failed emails from the notification_retry table.",
            "3. If outage > 30 min, switch to backup email provider.",
        ],
        "escalate_if": "Email delivery fails for policy confirmation or payment receipt notifications.",
        "tags": ["notification", "email", "vendor"],
    },
    {
        "id": "RB-020",
        "title": "notification-service: SMS Gateway Timeout",
        "service": "notification-service",
        "error_type": "SMSGatewayTimeout",
        "severity": "WARNING",
        "description": "The SMS gateway timed out. SMS notifications are delayed but not lost — they remain in the outbox queue.",
        "symptoms": ["SMS", "gateway timeout", "sms_gateway", "ReadTimeout", "twilio"],
        "resolution_steps": [
            "1. Check Twilio/SMS provider status.",
            "2. Messages will retry automatically from the outbox queue.",
            "3. No action needed unless outbox queue depth > 1000.",
        ],
        "escalate_if": "Outbox queue depth exceeds 1000 undelivered SMS.",
        "tags": ["notification", "sms", "timeout"],
    },
    {
        "id": "RB-021",
        "title": "notification-service: Pydantic Validation on Notification Payload",
        "service": "notification-service",
        "error_type": "PydanticValidationError",
        "severity": "ERROR",
        "description": "A notification payload failed validation, usually due to a missing recipient address or invalid channel enum.",
        "symptoms": ["ValidationError", "notification_payload", "recipient", "channel", "pydantic"],
        "resolution_steps": [
            "1. Log the rejected payload.",
            "2. Return 422 to the caller with field details.",
            "3. Ensure the calling service populates recipient correctly.",
        ],
        "escalate_if": "Validation errors affect mandatory regulatory notifications.",
        "tags": ["notification", "validation", "pydantic"],
    },
    # document-service
    {
        "id": "RB-022",
        "title": "document-service: GCS Upload Failure",
        "service": "document-service",
        "error_type": "GCSUploadFailure",
        "severity": "ERROR",
        "description": "A document upload to Google Cloud Storage failed, typically due to a permissions error or GCS outage.",
        "symptoms": ["GCS", "upload failure", "403 Forbidden", "storage bucket", "google cloud storage"],
        "resolution_steps": [
            "1. Check GCS bucket permissions for the service account.",
            "2. Verify the bucket exists and is in the correct region.",
            "3. Check GCS status dashboard for ongoing incidents.",
            "4. Retry the upload; implement exponential backoff if not present.",
        ],
        "escalate_if": "GCS is unreachable or service account permissions have changed.",
        "tags": ["document", "gcs", "upload"],
    },
    {
        "id": "RB-023",
        "title": "document-service: DB Connection on Metadata Write",
        "service": "document-service",
        "error_type": "DatabaseConnectionFailure",
        "severity": "ERROR",
        "description": "The document service failed to write metadata to the DB after a successful GCS upload, causing orphaned documents.",
        "symptoms": ["metadata write", "db connection", "document metadata", "OperationalError"],
        "resolution_steps": [
            "1. Check if the uploaded document has a corresponding DB record.",
            "2. If orphaned, run the reconciliation script: python scripts/reconcile_docs.py",
            "3. Investigate DB connectivity issue.",
        ],
        "escalate_if": "More than 10 orphaned documents are detected.",
        "tags": ["document", "database", "metadata"],
    },
    {
        "id": "RB-024",
        "title": "document-service: 500 on Document Retrieval",
        "service": "document-service",
        "error_type": "DocumentRetrieval500",
        "severity": "ERROR",
        "description": "Document retrieval endpoint returned a 500, often due to a missing or deleted GCS object.",
        "symptoms": ["500", "document retrieval", "NotFound", "GCS object", "retrieve"],
        "resolution_steps": [
            "1. Check if the GCS object exists: gsutil ls gs://docs-bucket/{document_id}",
            "2. If missing, check if it was accidentally deleted.",
            "3. Restore from GCS versioning if available.",
        ],
        "escalate_if": "Multiple documents are missing from GCS.",
        "tags": ["document", "retrieval", "500", "gcs"],
    },
    # audit-service
    {
        "id": "RB-025",
        "title": "audit-service: Pub/Sub Delivery Failure",
        "service": "audit-service",
        "error_type": "PubSubDeliveryFailure",
        "severity": "ERROR",
        "description": "Audit events failed to publish to the Pub/Sub topic, potentially causing compliance gaps.",
        "symptoms": ["Pub/Sub", "pubsub", "delivery failure", "publish failed", "audit event"],
        "resolution_steps": [
            "1. Check Pub/Sub topic and subscription health in GCP console.",
            "2. Verify service account has pubsub.publisher role.",
            "3. Retry failed events from the audit_retry_queue.",
            "4. Alert compliance team if audit gap exceeds 5 minutes.",
        ],
        "escalate_if": "Audit gap exceeds 5 minutes for any regulated event type.",
        "tags": ["audit", "pubsub", "compliance"],
    },
    {
        "id": "RB-026",
        "title": "audit-service: DB Write Timeout",
        "service": "audit-service",
        "error_type": "DatabaseWriteTimeout",
        "severity": "ERROR",
        "description": "Audit log writes to the DB are timing out, likely due to a high write volume or a slow disk.",
        "symptoms": ["write timeout", "audit", "DB write", "timeout", "auditdb"],
        "resolution_steps": [
            "1. Check DB write latency in monitoring.",
            "2. Check disk I/O on the DB node.",
            "3. Enable write batching if not already active.",
            "4. Scale up DB instance if disk I/O is saturated.",
        ],
        "escalate_if": "Audit writes are failing for more than 2 minutes.",
        "tags": ["audit", "database", "write-timeout"],
    },
    {
        "id": "RB-027",
        "title": "audit-service: Pydantic Validation on Audit Event",
        "service": "audit-service",
        "error_type": "PydanticValidationError",
        "severity": "ERROR",
        "description": "An audit event failed schema validation, usually because an upstream service sent an event without a required actor_id or event_type.",
        "symptoms": ["ValidationError", "audit_event", "actor_id", "event_type", "pydantic"],
        "resolution_steps": [
            "1. Log the rejected audit event.",
            "2. Identify the upstream service from the source field.",
            "3. Notify the upstream team to fix their event schema.",
            "4. Do not silently drop audit events — store in DLQ.",
        ],
        "escalate_if": "Regulated event types (claim_settled, payment_processed) are failing validation.",
        "tags": ["audit", "validation", "pydantic"],
    },
    # pricing-service
    {
        "id": "RB-028",
        "title": "pricing-service: 500 on Premium Calculation",
        "service": "pricing-service",
        "error_type": "PremiumCalculation500",
        "severity": "CRITICAL",
        "description": "The premium calculation endpoint threw a 500, blocking policy quoting. Usually caused by a division-by-zero in the rate table or a missing actuarial factor.",
        "symptoms": ["premium calculation", "500", "rate table", "ZeroDivisionError", "actuarial factor"],
        "resolution_steps": [
            "1. Pull the full stack trace.",
            "2. Check for ZeroDivisionError in the rate engine.",
            "3. Verify actuarial factor tables are fully loaded.",
            "4. Roll back the last rate table update if the issue appeared after a deploy.",
        ],
        "escalate_if": "Premium calc is failing for all product lines.",
        "tags": ["pricing", "premium", "500", "critical"],
    },
    {
        "id": "RB-029",
        "title": "pricing-service: DB Connection Pool Exhausted",
        "service": "pricing-service",
        "error_type": "DatabaseConnectionPoolExhausted",
        "severity": "CRITICAL",
        "description": "Pricing service DB pool is exhausted during quoting spikes.",
        "symptoms": ["connection pool exhausted", "HikariPool", "pricing", "pool timeout"],
        "resolution_steps": [
            "1. Check active connections: SELECT count(*) FROM pg_stat_activity WHERE datname='pricingdb';",
            "2. Kill idle connections if count > 80.",
            "3. Restart pricing-service pod.",
            "4. Increase pool size in config if load is consistently high.",
        ],
        "escalate_if": "Pool exhaustion blocks > 20% of quote requests.",
        "tags": ["pricing", "database", "connection-pool"],
    },
    {
        "id": "RB-030",
        "title": "pricing-service: Actuarial Data Vendor Timeout",
        "service": "pricing-service",
        "error_type": "ActuarialDataVendorTimeout",
        "severity": "ERROR",
        "description": "The actuarial data vendor API timed out, preventing real-time rate lookups. Fallback to cached rates is activated automatically.",
        "symptoms": ["actuarial", "vendor timeout", "rate lookup", "ActuarialAPI", "ReadTimeout"],
        "resolution_steps": [
            "1. Confirm fallback to cached rates is active (log: 'Using cached actuarial data').",
            "2. Check vendor status page.",
            "3. Alert actuarial team if cache is > 24 hours stale.",
        ],
        "escalate_if": "Cached rates are > 24 hours old and vendor is still down.",
        "tags": ["pricing", "actuarial", "vendor", "timeout"],
    },
]

# ── Helper data ───────────────────────────────────────────────────────────────

REGIONS = ["us-central1", "us-east1", "us-west2", "europe-west1"]

SERVICES = [rb["service"] for rb in RUNBOOKS]
SERVICE_SET = list(set(SERVICES))

def rand_trace():
    return uuid.uuid4().hex[:12]

def rand_span():
    return uuid.uuid4().hex[:8]

def rand_instance(service):
    suffix = uuid.uuid4().hex[:10]
    return f"pod-{service[:6]}-{suffix}"

BASE_TIME = datetime(2026, 5, 30, 8, 0, 0)

def make_timestamp(offset_seconds):
    t = BASE_TIME + timedelta(seconds=offset_seconds)
    return t.strftime("%Y-%m-%dT%H:%M:%S.") + f"{random.randint(0,999):03d}Z"

# ── Stack traces per error type ───────────────────────────────────────────────

STACK_TRACES = {
    "DatabaseConnectionPoolExhausted": (
        "Traceback (most recent call last):\n"
        "  File \"app/db/pool.py\", line 88, in acquire_connection\n"
        "    conn = pool.getconn(timeout=5.0)\n"
        "  File \"lib/hikari/pool.py\", line 312, in getconn\n"
        "    raise PoolTimeoutError('Connection pool exhausted after 5000ms')\n"
        "hikari.exceptions.PoolTimeoutError: Connection pool exhausted after 5000ms"
    ),
    "PydanticValidationError": (
        "Traceback (most recent call last):\n"
        "  File \"app/api/routes.py\", line 54, in create_resource\n"
        "    payload = Schema(**request.json)\n"
        "  File \"pydantic/main.py\", line 341, in __init__\n"
        "    raise ValidationError(errors, model)\n"
        "pydantic.error_wrappers.ValidationError: 1 validation error for Schema\n"
        "field_name\n"
        "  field required (type=value_error.missing)"
    ),
    "RenewalEndpoint500": (
        "Traceback (most recent call last):\n"
        "  File \"app/api/policy_routes.py\", line 112, in renew_policy\n"
        "    premium = pricing_client.calculate(policy_id)\n"
        "  File \"app/clients/pricing.py\", line 67, in calculate\n"
        "    return resp['premium']\n"
        "KeyError: 'premium'"
    ),
    "DatabaseQueryTimeout": (
        "Traceback (most recent call last):\n"
        "  File \"app/db/queries.py\", line 203, in search_claims\n"
        "    cursor.execute(sql, params, timeout=30)\n"
        "  File \"psycopg2/extensions.py\", line 120, in execute\n"
        "    raise QueryCanceledError('canceling statement due to statement timeout')\n"
        "psycopg2.extensions.QueryCanceledError: canceling statement due to statement timeout"
    ),
    "StatusUpdateEndpoint500": (
        "Traceback (most recent call last):\n"
        "  File \"app/api/claims_routes.py\", line 78, in update_status\n"
        "    claim.transition_to(new_status)\n"
        "  File \"app/models/claim.py\", line 55, in transition_to\n"
        "    raise InvalidStateTransition(f'{self.status} -> {new_status} not allowed')\n"
        "app.exceptions.InvalidStateTransition: CLOSED -> OPEN not allowed"
    ),
    "CreditBureauTimeout": (
        "Traceback (most recent call last):\n"
        "  File \"app/clients/credit_bureau.py\", line 44, in fetch_score\n"
        "    resp = requests.get(url, timeout=10)\n"
        "  File \"requests/adapters.py\", line 532, in send\n"
        "    raise ReadTimeout(e, request=request)\n"
        "requests.exceptions.ReadTimeout: HTTPSConnectionPool: Read timed out. (read timeout=10)"
    ),
    "RiskScoreCalculation500": (
        "Traceback (most recent call last):\n"
        "  File \"app/scoring/engine.py\", line 89, in calculate_risk\n"
        "    score = model.predict(features)\n"
        "  File \"app/scoring/ml_model.py\", line 34, in predict\n"
        "    raise FeatureMissingError('Required feature credit_utilization not found')\n"
        "app.scoring.exceptions.FeatureMissingError: Required feature credit_utilization not found"
    ),
    "PaymentGatewayFailure": (
        "Traceback (most recent call last):\n"
        "  File \"app/payments/gateway.py\", line 61, in charge\n"
        "    result = stripe.Charge.create(**params)\n"
        "  File \"stripe/api_resources/charge.py\", line 31, in create\n"
        "    raise CardError(err.get('message'), err.get('param'), err.get('code'))\n"
        "stripe.error.CardError: Your card was declined."
    ),
    "DatabaseDeadlock": (
        "Traceback (most recent call last):\n"
        "  File \"app/db/write.py\", line 77, in write_payment\n"
        "    session.commit()\n"
        "  File \"sqlalchemy/orm/session.py\", line 1450, in commit\n"
        "    self._transaction.commit()\n"
        "sqlalchemy.exc.OperationalError: (psycopg2.errors.DeadlockDetected) deadlock detected"
    ),
    "CreditBureau503": (
        "Traceback (most recent call last):\n"
        "  File \"app/vendor/credit.py\", line 38, in check_credit\n"
        "    resp = requests.get(endpoint, timeout=15)\n"
        "    raise VendorError(f'Credit bureau returned {resp.status_code}')\n"
        "app.vendor.exceptions.VendorError: Credit bureau returned 503"
    ),
    "FraudDetectionTimeout": (
        "Traceback (most recent call last):\n"
        "  File \"app/vendor/fraud.py\", line 52, in check_fraud\n"
        "    resp = requests.post(url, json=payload, timeout=8)\n"
        "  File \"requests/adapters.py\", line 532, in send\n"
        "    raise ReadTimeout(e, request=request)\n"
        "requests.exceptions.ReadTimeout: HTTPSConnectionPool: Read timed out. (read timeout=8)"
    ),
    "VendorRateLimitExceeded": (
        "Traceback (most recent call last):\n"
        "  File \"app/vendor/client.py\", line 29, in call\n"
        "    resp = session.get(url)\n"
        "    raise RateLimitError(f'429 Too Many Requests from {vendor}')\n"
        "app.vendor.exceptions.RateLimitError: 429 Too Many Requests from credit-bureau-api"
    ),
    "JWTValidation500": (
        "Traceback (most recent call last):\n"
        "  File \"app/auth/middleware.py\", line 33, in validate_token\n"
        "    payload = jwt.decode(token, key, algorithms=['RS256'])\n"
        "  File \"jose/jwt.py\", line 100, in decode\n"
        "    raise JWTError('Signature verification failed')\n"
        "jose.exceptions.JWTError: Signature verification failed"
    ),
    "DatabaseConnectionFailure": (
        "Traceback (most recent call last):\n"
        "  File \"app/db/connection.py\", line 22, in get_connection\n"
        "    conn = psycopg2.connect(dsn)\n"
        "  File \"psycopg2/__init__.py\", line 122, in connect\n"
        "    conn = _connect(dsn, connection_factory=connection_factory, **kwasync)\n"
        "psycopg2.OperationalError: could not connect to server: Connection refused"
    ),
    "RedisCacheConnectionFailure": (
        "Traceback (most recent call last):\n"
        "  File \"app/cache/redis_client.py\", line 18, in get_session\n"
        "    return self.client.get(key)\n"
        "  File \"redis/client.py\", line 902, in get\n"
        "    return self.execute_command('GET', name)\n"
        "redis.exceptions.ConnectionError: Error 111 connecting to localhost:6379. Connection refused."
    ),
    "EmailVendorFailure": (
        "Traceback (most recent call last):\n"
        "  File \"app/notifications/email.py\", line 45, in send\n"
        "    response = sendgrid_client.send(message)\n"
        "  File \"sendgrid/sendgrid.py\", line 54, in send\n"
        "    raise SendGridException(f'API error: {resp.status_code}')\n"
        "sendgrid.exceptions.SendGridException: API error: 500"
    ),
    "SMSGatewayTimeout": (
        "Traceback (most recent call last):\n"
        "  File \"app/notifications/sms.py\", line 31, in send_sms\n"
        "    resp = twilio_client.messages.create(**params)\n"
        "  File \"twilio/rest/api/v2010/account/message.py\", line 73, in create\n"
        "    raise TwilioRestException(status=504, uri=uri, msg='Gateway Timeout')\n"
        "twilio.base.exceptions.TwilioRestException: HTTP 504 error: Gateway Timeout"
    ),
    "GCSUploadFailure": (
        "Traceback (most recent call last):\n"
        "  File \"app/storage/gcs.py\", line 38, in upload\n"
        "    blob.upload_from_file(f)\n"
        "  File \"google/cloud/storage/blob.py\", line 2168, in upload_from_file\n"
        "    raise exceptions.Forbidden(message)\n"
        "google.api_core.exceptions.Forbidden: 403 POST https://storage.googleapis.com: insufficient permissions"
    ),
    "DocumentRetrieval500": (
        "Traceback (most recent call last):\n"
        "  File \"app/api/document_routes.py\", line 55, in get_document\n"
        "    data = gcs_client.download(document_id)\n"
        "  File \"app/storage/gcs.py\", line 61, in download\n"
        "    raise exceptions.NotFound(f'Object {document_id} not found')\n"
        "google.api_core.exceptions.NotFound: 404 GET: No such object"
    ),
    "PubSubDeliveryFailure": (
        "Traceback (most recent call last):\n"
        "  File \"app/audit/publisher.py\", line 27, in publish\n"
        "    future = publisher.publish(topic_path, data)\n"
        "    future.result(timeout=30)\n"
        "  File \"google/cloud/pubsub_v1/futures.py\", line 77, in result\n"
        "    raise exception\n"
        "google.api_core.exceptions.DeadlineExceeded: 504 Deadline Exceeded"
    ),
    "DatabaseWriteTimeout": (
        "Traceback (most recent call last):\n"
        "  File \"app/audit/writer.py\", line 33, in write_event\n"
        "    session.execute(insert_stmt)\n"
        "    session.commit()\n"
        "sqlalchemy.exc.OperationalError: (psycopg2.OperationalError) SSL connection has been closed unexpectedly"
    ),
    "PremiumCalculation500": (
        "Traceback (most recent call last):\n"
        "  File \"app/pricing/calculator.py\", line 77, in calculate_premium\n"
        "    base_rate = rate_table[territory_code]\n"
        "    return base_rate / risk_factor\n"
        "ZeroDivisionError: division by zero"
    ),
    "ActuarialDataVendorTimeout": (
        "Traceback (most recent call last):\n"
        "  File \"app/pricing/actuarial_client.py\", line 43, in fetch_rates\n"
        "    resp = requests.get(endpoint, timeout=12)\n"
        "  File \"requests/adapters.py\", line 532, in send\n"
        "    raise ReadTimeout(e, request=request)\n"
        "requests.exceptions.ReadTimeout: HTTPSConnectionPool: Read timed out. (read timeout=12)"
    ),
}

# Message variations per runbook (3–4 variations each)
RUNBOOK_MESSAGES = {
    "RB-001": [
        "HikariPool-1 connection acquisition timed out after 5000ms — pool size 20/20 in use",
        "Unable to acquire DB connection from pool; all 20 connections exhausted",
        "Connection pool exhausted: waited 5000ms for available connection to policydb",
        "DatabaseConnectionPoolExhausted: pool_size=20, waiting_threads=14",
    ],
    "RB-002": [
        "ValidationError: 1 validation error for PolicyCreate — policy_start_date: field required",
        "Pydantic validation failed on policy create: coverage_amount must be > 0",
        "Request rejected: pydantic.ValidationError — insured_name field required (type=value_error.missing)",
        "PolicyCreate schema validation error: policy_type must be one of ['AUTO', 'HOME', 'LIFE']",
    ],
    "RB-003": [
        "Unhandled exception in POST /policies/38291/renew — KeyError: 'premium'",
        "500 Internal Server Error on renewal endpoint for policy_id=90123",
        "NullPointerException in renew_policy: pricing_client returned null premium",
        "Renewal endpoint 500: actuarial factor missing for territory_code=CA-07",
    ],
    "RB-004": [
        "Query execution timeout after 30000ms on table 'claims_index'",
        "DB query timed out (30s) during claims search for date_range=2025-01-01..2026-01-01",
        "Statement timeout: SELECT on claims_index exceeded 30000ms",
        "Slow query killed after 30s on claims_index — missing index suspected",
    ],
    "RB-005": [
        "Pydantic validation failed: claim_submit — incident_date field required",
        "ValidationError on claim submission: claim_type must be in ['COLLISION','THEFT','LIABILITY']",
        "claim_submit schema error: policy_id is not a valid UUID",
        "ClaimSubmit validation error: damage_amount exceeds maximum allowed value",
    ],
    "RB-006": [
        "Unhandled exception in PATCH /claims/7741/status — InvalidStateTransition: CLOSED -> OPEN not allowed",
        "500 on claim status update for claim_id=55982: state machine violation",
        "InvalidStateTransition raised: cannot reopen a closed claim",
        "Claim status endpoint 500: PAID -> DISPUTED transition not permitted",
    ],
    "RB-007": [
        "ReadTimeout: credit bureau API did not respond within 10s",
        "Credit bureau vendor timeout after 10000ms — underwriting request queued",
        "Experian API ReadTimeout: underwriting blocked for applicant_id=AA-9923",
        "CreditBureauTimeout: 3 retries exhausted, request will be reprocessed",
    ],
    "RB-008": [
        "FeatureMissingError: required feature credit_utilization not found in feature store",
        "Risk scoring engine 500: ML model input missing debt_to_income_ratio",
        "scoring engine threw 500 — feature vector incomplete for policy_id=71003",
        "RiskScoreCalculation500: NullFeatureException — prior_claims_count is null",
    ],
    "RB-009": [
        "ValidationError: risk_profile — credit_score must be between 300 and 850",
        "Pydantic error on risk profile submit: state field required",
        "risk_profile validation failed: annual_income must be a positive number",
        "RiskProfile schema error: address.zip_code is not a valid 5-digit ZIP",
    ],
    "RB-010": [
        "stripe.error.CardError: Your card was declined — charge_id=ch_3Nx2kLGB4",
        "Payment gateway failure: Braintree returned non-retriable error code 2046",
        "PaymentGatewayFailure: Stripe returned 402 — do_not_honor",
        "charge failed: gateway error code 2000 from Braintree for transaction_id=TXN-88821",
    ],
    "RB-011": [
        "sqlalchemy.exc.OperationalError: deadlock detected on payment record write",
        "DB deadlock on payments table — transaction rolled back automatically",
        "DeadlockDetected: concurrent update conflict on payment_id=PMT-44820",
        "payment write deadlock: two concurrent transactions on row payment_id=PMT-88133",
    ],
    "RB-012": [
        "ValidationError: payment_request — amount must be greater than 0",
        "Pydantic error on payment request: currency_code 'XYZ' is not a valid ISO 4217 code",
        "payment_request schema validation failed: card_number field required",
        "PaymentRequest validation error: expiry_date is in the past",
    ],
    "RB-013": [
        "Credit bureau returned 503 Service Unavailable — vendor overloaded",
        "VendorError: credit bureau endpoint returned 503",
        "503 from Experian credit bureau — switching to backup endpoint",
        "CreditBureau503: upstream vendor returned ServiceUnavailable after 2 retries",
    ],
    "RB-014": [
        "ReadTimeout: fraud detection API did not respond within 8s",
        "FraudDetectionTimeout: 3 retries exhausted for policy_id=PL-77301",
        "Fraud API timed out — policy flagged for manual review",
        "FraudAPI ReadTimeout after 8000ms: request_id=FD-93012",
    ],
    "RB-015": [
        "429 Too Many Requests from credit-bureau-api — rate limit exceeded",
        "VendorRateLimitExceeded: throttled by fraud-detection-vendor at 100 req/min",
        "Rate limit hit: credit bureau API returned 429 — backing off 60s",
        "Vendor throttle: 429 from actuarial-data-api — quota exhausted",
    ],
    "RB-016": [
        "JWTError: Signature verification failed for token issued by auth-service",
        "JWT validation threw 500 — key rotation may have caused stale JWKS cache",
        "jose.exceptions.JWTError: invalid token signature — all auth requests failing",
        "JWT500: JWKS endpoint returned stale keys after rotation at 02:15 UTC",
    ],
    "RB-017": [
        "psycopg2.OperationalError: could not connect to server: Connection refused on authdb",
        "DB connection failure on login: authdb unreachable",
        "auth-service cannot connect to user database — all logins failing",
        "OperationalError: Connection refused to authdb:5432 — login endpoint returning 503",
    ],
    "RB-018": [
        "redis.exceptions.ConnectionError: Error 111 connecting to redis:6379 — session lookup failed",
        "Redis cache connection refused — falling back to DB for session validation",
        "RedisCacheConnectionFailure: cache is unreachable, session reads are hitting DB",
        "ConnectionError to Redis — auth latency increased 10x due to DB fallback",
    ],
    "RB-019": [
        "SendGridException: API error 500 — email delivery failed for notification_id=NOTIF-5521",
        "Email vendor failure: SES returned 500 for recipient noreply@example.com",
        "email delivery failed: SendGrid returned InternalServerError",
        "EmailVendorFailure: could not deliver policy confirmation email — retrying",
    ],
    "RB-020": [
        "TwilioRestException: HTTP 504 Gateway Timeout — SMS not delivered",
        "SMS gateway timeout after 15s for message_id=SMS-8812",
        "Twilio 504: sms_gateway timed out — message queued for retry",
        "SMSGatewayTimeout: ReadTimeout after 15000ms sending to +1555XXXXXXX",
    ],
    "RB-021": [
        "ValidationError: notification_payload — recipient field required",
        "Pydantic error on notification: channel must be one of ['EMAIL','SMS','PUSH']",
        "notification_payload validation failed: template_id is not a valid UUID",
        "NotificationPayload schema error: recipient.email is not a valid email address",
    ],
    "RB-022": [
        "google.api_core.exceptions.Forbidden: 403 POST GCS upload — insufficient permissions",
        "GCS upload failure: service account lacks storage.objects.create on docs-bucket",
        "GCSUploadFailure: 403 Forbidden on blob.upload_from_file for document_id=DOC-3312",
        "GCS upload error: bucket docs-bucket-prod returned 403 for policy document",
    ],
    "RB-023": [
        "psycopg2.OperationalError: could not connect to documentdb — metadata write failed",
        "document metadata write failed: DB connection refused after GCS upload succeeded",
        "DatabaseConnectionFailure on metadata write — orphaned document in GCS: DOC-8811",
        "metadata write OperationalError: documentdb connection pool timeout",
    ],
    "RB-024": [
        "google.api_core.exceptions.NotFound: 404 GET — object DOC-7731 not found in GCS",
        "document retrieval 500: GCS object missing for document_id=DOC-4421",
        "DocumentRetrieval500: blob not found in docs-bucket for policy_id=PL-9923",
        "500 on /documents/DOC-1109 — GCS object has been deleted",
    ],
    "RB-025": [
        "google.api_core.exceptions.DeadlineExceeded: Pub/Sub publish timed out for audit_event",
        "PubSubDeliveryFailure: audit topic publish failed — event_id=AUD-7721",
        "Pub/Sub delivery error: DeadlineExceeded after 30s for claim_settled event",
        "audit event failed to publish to pubsub: 504 Deadline Exceeded",
    ],
    "RB-026": [
        "sqlalchemy.exc.OperationalError: SSL connection closed unexpectedly on audit DB write",
        "audit DB write timeout: INSERT on audit_events exceeded statement timeout",
        "DatabaseWriteTimeout: auditdb write failed after 10s for 50 queued events",
        "write timeout on auditdb — high I/O load suspected",
    ],
    "RB-027": [
        "ValidationError: audit_event — actor_id field required",
        "Pydantic error on audit event: event_type must be a non-empty string",
        "audit_event schema validation failed: resource_id is not a valid UUID",
        "AuditEvent validation error: timestamp is not a valid ISO 8601 datetime",
    ],
    "RB-028": [
        "ZeroDivisionError: division by zero in calculate_premium — risk_factor=0 for territory CA-07",
        "PremiumCalculation500: rate_table key error for product_code=HO-3",
        "500 on /pricing/calculate — actuarial factor missing for applicant age group 18-25",
        "premium calculation 500: ZeroDivisionError in rate engine for policy_type=FLOOD",
    ],
    "RB-029": [
        "HikariPool-1 timeout on pricingdb — pool 20/20 in use during quote spike",
        "pricingdb connection pool exhausted — 14 threads waiting for a connection",
        "DatabaseConnectionPoolExhausted on pricing service: pool_max=20 all in use",
        "Connection pool timeout on pricingdb after 5000ms — high quote volume",
    ],
    "RB-030": [
        "ReadTimeout: actuarial data API did not respond within 12s — using cached rates",
        "ActuarialAPI ReadTimeout after 12000ms — fallback to cached actuarial data",
        "actuarial vendor timeout: falling back to rates cached at 2026-05-29T14:00:00Z",
        "ActuarialDataVendorTimeout: 3 retries failed — cache age 6h, within threshold",
    ],
}

# Severity for each runbook
def runbook_severity(rb):
    return rb["severity"]

# ── Novel errors (not in runbooks) ────────────────────────────────────────────

NOVEL_ERRORS = [
    {
        "service": "policy-service",
        "severity": "ERROR",
        "error_type": "EncryptionKeyRotationFailure",
        "message": "Failed to re-encrypt policy data after key rotation — encryption service returned 500",
        "stack_trace": (
            "Traceback (most recent call last):\n"
            "  File \"app/crypto/key_manager.py\", line 55, in rotate\n"
            "    new_ciphertext = kms.encrypt(plaintext, new_key_id)\n"
            "  File \"google/cloud/kms_v1/services/key_management_service.py\", line 422, in encrypt\n"
            "    raise core_exceptions.InternalServerError('KMS internal error')\n"
            "google.api_core.exceptions.InternalServerError: KMS internal error"
        ),
    },
    {
        "service": "claims-service",
        "severity": "CRITICAL",
        "error_type": "DataCorruption",
        "message": "claim_id=CLM-7721 has duplicate records with conflicting status — data inconsistency detected",
        "stack_trace": (
            "Traceback (most recent call last):\n"
            "  File \"app/claims/integrity.py\", line 29, in validate_claim\n"
            "    assert len(results) == 1, f'Expected 1 record, got {len(results)}'\n"
            "AssertionError: Expected 1 record, got 3"
        ),
    },
    {
        "service": "underwriting-service",
        "severity": "ERROR",
        "error_type": "FeatureStoreSyncLag",
        "message": "Feature store sync lag: credit_score feature is 4 hours stale for applicant_id=AP-3301",
        "stack_trace": (
            "Traceback (most recent call last):\n"
            "  File \"app/features/store.py\", line 68, in get_feature\n"
            "    if feature_age > MAX_AGE:\n"
            "    raise StaleFatureError(f'Feature {name} is {age}h stale, max allowed {MAX_AGE}h')\n"
            "app.features.exceptions.StaleFeatureError: Feature credit_score is 4h stale, max allowed 1h"
        ),
    },
    {
        "service": "payment-service",
        "severity": "CRITICAL",
        "error_type": "DuplicateChargeDetected",
        "message": "Duplicate charge detected: payment_id=PMT-9901 charged twice within 2s — idempotency key collision",
        "stack_trace": (
            "Traceback (most recent call last):\n"
            "  File \"app/payments/idempotency.py\", line 41, in check\n"
            "    raise DuplicatePaymentError(f'Idempotency key {key} already used')\n"
            "app.payments.exceptions.DuplicatePaymentError: Idempotency key pmk_9901 already used"
        ),
    },
    {
        "service": "auth-service",
        "severity": "ERROR",
        "error_type": "MFAProviderFailure",
        "message": "MFA provider (Okta) returned 500 — multi-factor authentication unavailable",
        "stack_trace": (
            "Traceback (most recent call last):\n"
            "  File \"app/auth/mfa.py\", line 33, in verify_otp\n"
            "    resp = okta_client.verify(otp, user_id)\n"
            "    raise MFAProviderError(f'Okta returned {resp.status_code}')\n"
            "app.auth.exceptions.MFAProviderError: Okta returned 500"
        ),
    },
    {
        "service": "notification-service",
        "severity": "ERROR",
        "error_type": "TemplateRenderFailure",
        "message": "Jinja2 template render failure for template_id=TMPL-EMAIL-RENEWAL — undefined variable 'policy_end_date'",
        "stack_trace": (
            "Traceback (most recent call last):\n"
            "  File \"app/notifications/renderer.py\", line 29, in render\n"
            "    return template.render(context)\n"
            "  File \"jinja2/environment.py\", line 1301, in render\n"
            "    raise UndefinedError(f\"'policy_end_date' is undefined\")\n"
            "jinja2.exceptions.UndefinedError: 'policy_end_date' is undefined"
        ),
    },
    {
        "service": "document-service",
        "severity": "WARNING",
        "error_type": "DocumentScanVirusDetected",
        "message": "Uploaded document DOC-5521 flagged by ClamAV scan — file quarantined",
        "stack_trace": (
            "Traceback (most recent call last):\n"
            "  File \"app/documents/scanner.py\", line 44, in scan\n"
            "    result = clamav.scan(file_path)\n"
            "    if result.infected:\n"
            "    raise VirusDetectedError(f'Threat found: {result.threat_name}')\n"
            "app.documents.exceptions.VirusDetectedError: Threat found: Win.Trojan.GenericKD"
        ),
    },
    {
        "service": "audit-service",
        "severity": "ERROR",
        "error_type": "ComplianceReportGenerationFailure",
        "message": "SOX compliance report generation failed for quarter Q1-2026 — missing audit_events for date range",
        "stack_trace": (
            "Traceback (most recent call last):\n"
            "  File \"app/audit/reports.py\", line 88, in generate_sox_report\n"
            "    events = db.query(AuditEvent).filter(date_range).all()\n"
            "    assert len(events) > 0, 'No audit events found for period'\n"
            "AssertionError: No audit events found for period Q1-2026"
        ),
    },
    {
        "service": "pricing-service",
        "severity": "ERROR",
        "error_type": "RateTableVersionConflict",
        "message": "Rate table version conflict: v2.1 and v2.2 both active simultaneously — pricing non-deterministic",
        "stack_trace": (
            "Traceback (most recent call last):\n"
            "  File \"app/pricing/rate_table.py\", line 61, in load\n"
            "    if len(active_versions) > 1:\n"
            "    raise RateTableConflictError(f'Multiple active versions: {active_versions}')\n"
            "app.pricing.exceptions.RateTableConflictError: Multiple active versions: ['v2.1', 'v2.2']"
        ),
    },
    {
        "service": "vendor-integration-service",
        "severity": "ERROR",
        "error_type": "VendorContractExpired",
        "message": "API contract with flood-data-vendor expired — all flood risk lookups returning 403 Forbidden",
        "stack_trace": (
            "Traceback (most recent call last):\n"
            "  File \"app/vendor/flood.py\", line 27, in get_flood_zone\n"
            "    resp = requests.get(endpoint, headers=auth_headers)\n"
            "    raise ContractExpiredError(f'Vendor returned 403: contract expired')\n"
            "app.vendor.exceptions.ContractExpiredError: Vendor returned 403: contract expired"
        ),
    },
    {
        "service": "policy-service",
        "severity": "WARNING",
        "error_type": "ConfigDriftDetected",
        "message": "Config drift: policy-service pod config-hash mismatch across 3 replicas — inconsistent behaviour possible",
        "stack_trace": (
            "Traceback (most recent call last):\n"
            "  File \"app/startup/config_check.py\", line 18, in verify_config_hash\n"
            "    raise ConfigDriftWarning(f'Hash mismatch: expected {expected}, got {actual}')\n"
            "app.exceptions.ConfigDriftWarning: Hash mismatch: expected abc123, got def456"
        ),
    },
    {
        "service": "claims-service",
        "severity": "ERROR",
        "error_type": "ExternalLegalAPIFailure",
        "message": "Legal document retrieval API returned 500 — court records unavailable for claim CLM-4421",
        "stack_trace": (
            "Traceback (most recent call last):\n"
            "  File \"app/claims/legal.py\", line 38, in fetch_court_records\n"
            "    resp = legal_api.get(case_number)\n"
            "    raise LegalAPIError(f'Legal API returned {resp.status_code}')\n"
            "app.claims.exceptions.LegalAPIError: Legal API returned 500"
        ),
    },
    {
        "service": "underwriting-service",
        "severity": "CRITICAL",
        "error_type": "SanctionsListMatchFound",
        "message": "OFAC sanctions list match found for applicant_id=AP-8812 — policy issuance blocked",
        "stack_trace": (
            "Traceback (most recent call last):\n"
            "  File \"app/compliance/sanctions.py\", line 55, in screen\n"
            "    if match_score > THRESHOLD:\n"
            "    raise SanctionsMatchError(f'Applicant matches OFAC list: score={match_score}')\n"
            "app.compliance.exceptions.SanctionsMatchError: Applicant matches OFAC list: score=0.97"
        ),
    },
    {
        "service": "payment-service",
        "severity": "ERROR",
        "error_type": "CurrencyConversionAPIFailure",
        "message": "Currency conversion API (XE.com) returned 503 — multi-currency payments blocked",
        "stack_trace": (
            "Traceback (most recent call last):\n"
            "  File \"app/payments/currency.py\", line 31, in convert\n"
            "    resp = xe_client.get_rate(from_ccy, to_ccy)\n"
            "    raise CurrencyAPIError(f'XE returned {resp.status_code}')\n"
            "app.payments.exceptions.CurrencyAPIError: XE returned 503"
        ),
    },
    {
        "service": "auth-service",
        "severity": "ERROR",
        "error_type": "SAMLAssertionFailure",
        "message": "SAML assertion from enterprise IdP rejected — certificate thumbprint mismatch",
        "stack_trace": (
            "Traceback (most recent call last):\n"
            "  File \"app/auth/saml.py\", line 62, in validate_assertion\n"
            "    if cert_thumbprint != expected:\n"
            "    raise SAMLValidationError('Certificate thumbprint mismatch')\n"
            "app.auth.exceptions.SAMLValidationError: Certificate thumbprint mismatch"
        ),
    },
    {
        "service": "notification-service",
        "severity": "WARNING",
        "error_type": "NotificationDeduplicationFailure",
        "message": "Deduplication check failed — notification NOTIF-7721 may have been sent twice to the same recipient",
        "stack_trace": (
            "Traceback (most recent call last):\n"
            "  File \"app/notifications/dedup.py\", line 23, in check_duplicate\n"
            "    existing = redis.get(dedup_key)\n"
            "  File \"redis/client.py\", line 902, in get\n"
            "    raise ConnectionError('Redis unavailable — dedup check skipped')\n"
            "redis.exceptions.ConnectionError: Redis unavailable — dedup check skipped"
        ),
    },
    {
        "service": "document-service",
        "severity": "ERROR",
        "error_type": "PDFRenderingFailure",
        "message": "PDF rendering engine (WeasyPrint) crashed generating policy document for policy_id=PL-7731",
        "stack_trace": (
            "Traceback (most recent call last):\n"
            "  File \"app/documents/renderer.py\", line 47, in render_pdf\n"
            "    html = weasyprint.HTML(string=html_content)\n"
            "    pdf = html.write_pdf()\n"
            "  File \"weasyprint/__init__.py\", line 112, in write_pdf\n"
            "    raise LayoutError('Failed to layout page 3: font not found')\n"
            "weasyprint.LayoutError: Failed to layout page 3: font not found"
        ),
    },
    {
        "service": "audit-service",
        "severity": "ERROR",
        "error_type": "AuditRetentionPolicyViolation",
        "message": "Audit retention policy violation: 1,240 audit records older than 7 years were not purged by scheduled job",
        "stack_trace": (
            "Traceback (most recent call last):\n"
            "  File \"app/audit/retention.py\", line 34, in purge_old_records\n"
            "    result = db.execute(delete_stmt)\n"
            "  File \"sqlalchemy/engine/base.py\", line 1412, in execute\n"
            "    raise OperationalError('statement timeout during bulk delete')\n"
            "sqlalchemy.exc.OperationalError: statement timeout during bulk delete"
        ),
    },
    {
        "service": "pricing-service",
        "severity": "WARNING",
        "error_type": "PricingModelDrift",
        "message": "ML pricing model output distribution drifted 3.2 sigma from baseline — manual review recommended",
        "stack_trace": (
            "Traceback (most recent call last):\n"
            "  File \"app/pricing/drift_detector.py\", line 41, in check_drift\n"
            "    if drift_score > SIGMA_THRESHOLD:\n"
            "    raise ModelDriftWarning(f'Drift detected: {drift_score:.2f} sigma')\n"
            "app.pricing.exceptions.ModelDriftWarning: Drift detected: 3.21 sigma"
        ),
    },
    {
        "service": "vendor-integration-service",
        "severity": "ERROR",
        "error_type": "WebhookSignatureVerificationFailure",
        "message": "Incoming webhook from payment-gateway failed HMAC signature verification — request rejected",
        "stack_trace": (
            "Traceback (most recent call last):\n"
            "  File \"app/vendor/webhook.py\", line 38, in verify_signature\n"
            "    if computed_sig != provided_sig:\n"
            "    raise WebhookVerificationError('HMAC mismatch — possible spoofed request')\n"
            "app.vendor.exceptions.WebhookVerificationError: HMAC mismatch — possible spoofed request"
        ),
    },
]

# ── Generate logs ─────────────────────────────────────────────────────────────

def severity_for_level(sev):
    """Map runbook severity to log severity with some variation."""
    if sev == "CRITICAL":
        return random.choice(["CRITICAL", "CRITICAL", "ERROR"])
    elif sev == "ERROR":
        return random.choice(["ERROR", "ERROR", "WARNING"])
    elif sev == "WARNING":
        return random.choice(["WARNING", "INFO", "WARNING"])
    return "INFO"


def generate_logs():
    logs = []
    time_offset = 0

    # 140 runbook-matched logs
    runbook_ids = [rb["id"] for rb in RUNBOOKS]
    # Distribute 140 across 30 runbooks (~4-5 each)
    matched_assignments = []
    for rb_id in runbook_ids:
        matched_assignments.extend([rb_id] * 4)
    # Add 20 more randomly
    matched_assignments.extend(random.choices(runbook_ids, k=20))
    random.shuffle(matched_assignments)
    matched_assignments = matched_assignments[:140]

    for rb_id in matched_assignments:
        rb = next(r for r in RUNBOOKS if r["id"] == rb_id)
        messages = RUNBOOK_MESSAGES[rb_id]
        msg = random.choice(messages)
        stack = STACK_TRACES.get(rb["error_type"], "No stack trace available.")
        sev = severity_for_level(rb["severity"])
        time_offset += random.randint(3, 25)

        logs.append({
            "timestamp": make_timestamp(time_offset),
            "service": rb["service"],
            "severity": sev,
            "error_type": rb["error_type"],
            "message": msg,
            "stack_trace": stack,
            "trace_id": rand_trace(),
            "span_id": rand_span(),
            "instance": rand_instance(rb["service"]),
            "region": random.choice(REGIONS),
            "runbook_ref": rb_id,
        })

    # 60 novel logs
    for i in range(60):
        novel = NOVEL_ERRORS[i % len(NOVEL_ERRORS)]
        time_offset += random.randint(3, 25)
        logs.append({
            "timestamp": make_timestamp(time_offset),
            "service": novel["service"],
            "severity": novel["severity"],
            "error_type": novel["error_type"],
            "message": novel["message"],
            "stack_trace": novel["stack_trace"],
            "trace_id": rand_trace(),
            "span_id": rand_span(),
            "instance": rand_instance(novel["service"]),
            "region": random.choice(REGIONS),
            "runbook_ref": None,
        })

    # Sort by timestamp and return
    logs.sort(key=lambda x: x["timestamp"])
    return logs


def main():
    out_dir = Path("data")
    out_dir.mkdir(exist_ok=True)

    # Write runbooks
    runbooks_path = out_dir / "runbooks.json"
    with open(runbooks_path, "w") as f:
        json.dump(RUNBOOKS, f, indent=2)
    print(f"✓ Wrote {len(RUNBOOKS)} runbooks to {runbooks_path}")

    # Write logs
    logs = generate_logs()
    logs_path = out_dir / "synthetic_logs.json"
    with open(logs_path, "w") as f:
        json.dump(logs, f, indent=2)
    print(f"✓ Wrote {len(logs)} logs to {logs_path}")

    # Severity distribution
    from collections import Counter
    dist = Counter(l["severity"] for l in logs)
    print(f"  Severity distribution: {dict(dist)}")
    matched = sum(1 for l in logs if l["runbook_ref"] is not None)
    print(f"  Runbook-matched: {matched}, Novel: {len(logs) - matched}")


if __name__ == "__main__":
    main()
