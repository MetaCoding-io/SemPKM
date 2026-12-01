"""Event metadata RDF vocabulary constants.

Defines the RDF predicates used in event named graphs for metadata
(type, timestamp, operation, affected IRIs, description) and the
state graph type marker.

PROV-O Alignment (M006/S01):
- sempkm:timestamp     → prov:startedAtTime
- sempkm:performedBy   → prov:wasAssociatedWith
- sempkm:description   → rdfs:label
- sempkm:Event declared rdfs:subClassOf prov:Activity (D104)

Custom predicates kept (no PROV-O equivalents):
- sempkm:operationType, sempkm:affectedIRI, sempkm:performedByRole
"""

from rdflib import URIRef
from rdflib.namespace import RDFS

from app.rdf.namespaces import PROV, SEMPKM

# Event type (rdf:type value for events)
# Note: sempkm:Event rdfs:subClassOf prov:Activity (D104)
# New events dual-write rdf:type prov:Activity alongside sempkm:Event (GH #115).
EVENT_TYPE = SEMPKM.Event
EVENT_ACTIVITY_TYPE = PROV.Activity

# Event metadata predicates (PROV-O aligned)
EVENT_TIMESTAMP = PROV.startedAtTime       # was SEMPKM.timestamp
EVENT_OPERATION = SEMPKM.operationType     # no PROV-O equivalent
EVENT_AFFECTED = SEMPKM.affectedIRI        # no PROV-O equivalent
EVENT_DESCRIPTION = RDFS.label             # was SEMPKM.description

# User & delegated-actor provenance predicates (W3C PROV-O, GH #115)
EVENT_PERFORMED_BY = PROV.wasAssociatedWith      # was SEMPKM.performedBy
EVENT_PERFORMED_BY_ROLE = SEMPKM.performedByRole  # no PROV-O equivalent (D090)
EVENT_ACTED_ON_BEHALF_OF = PROV.actedOnBehalfOf  # agent prov:actedOnBehalfOf delegator
EVENT_HAD_PLAN = PROV.hadPlan                    # activity prov:hadPlan grant/behavior IRI

# Monotonic sequence & idempotency metadata (Agents Epic Phase 0: GH #112, #113)
EVENT_SEQUENCE = SEMPKM.sequence
EVENT_IDEMPOTENCY_KEY = SEMPKM.idempotencyKey
EVENT_PAYLOAD_HASH = SEMPKM.payloadHash
EVENT_IDEMPOTENCY_PRINCIPAL = SEMPKM.idempotencyPrincipal
EVENT_COMMAND_RESULTS = SEMPKM.commandResultsJson

# System actor IRI for system-initiated operations
SYSTEM_ACTOR_IRI = URIRef("urn:sempkm:system")

# State graph type marker (for sentinel triple)
STATE_GRAPH_TYPE = SEMPKM.StateGraph

# Bulk event metadata (M009/S05/T03)
BULK_EVENT_TYPE = SEMPKM.BulkEvent
EVENT_SUMMARY = SEMPKM.summary
EVENT_SOURCE = SEMPKM.source
EVENT_OPERATION_COUNT = SEMPKM.operationCount
EVENT_AFFECTED_COUNT = SEMPKM.affectedCount
