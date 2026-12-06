"""Every SPARQL query the agents use, in one place (no ad-hoc query strings elsewhere).

Variables such as ?run or ?finding are bound at call time with
`KnowledgeGraph.sparql(QUERY, run=...)`, never by string formatting, so data can
never change the shape of a query (the SPARQL version of SQL injection).
"""

_PREFIXES = """
PREFIX kyudo: <https://example.org/kyudo#>
PREFIX prov:  <http://www.w3.org/ns/prov#>
PREFIX rdfs:  <http://www.w3.org/2000/01/rdf-schema#>
"""

_FINDING_FIELDS = """
    ?f a kyudo:Finding ;
       kyudo:findingId ?id ;
       kyudo:kind ?kind ;
       rdfs:label ?label ;
       prov:wasAttributedTo ?agentIri ;
       prov:wasDerivedFrom ?source_url ;
       prov:generatedAtTime ?generated_at ;
       kyudo:confidence ?confidence .
    # agent name from its IRI (kyudo:agent/student -> "student"); the agent's own
    # triples live in the group graph, so we do not join on them inside GRAPH ?run.
    BIND(STRAFTER(STR(?agentIri), "#agent/") AS ?agent)
    OPTIONAL { ?f kyudo:aboutId ?about }
    OPTIONAL { ?f kyudo:dueDate ?due }
    OPTIONAL { ?f kyudo:sourceText ?source_text }
    OPTIONAL { ?f kyudo:verification ?v . BIND(STRAFTER(STR(?v), "#") AS ?verification) }
"""

# All findings written during one run (bind ?run to the run's named graph).
RUN_FINDINGS = (
    _PREFIXES
    + """
SELECT ?id ?kind ?label ?about ?due ?agent ?source_url ?generated_at ?confidence
       ?source_text ?verification
WHERE { GRAPH ?run {"""
    + _FINDING_FIELDS
    + """ } }
ORDER BY ?kind ?due ?id
"""
)

# Open action items from past meetings (the long-lived group graph).
OPEN_ACTION_ITEMS = (
    _PREFIXES
    + """
SELECT ?id ?kind ?label ?about ?due ?agent ?source_url ?generated_at ?confidence
       ?source_text ?verification
WHERE { GRAPH <https://example.org/kyudo#graph/group> {"""
    + _FINDING_FIELDS
    + """ ?f kyudo:status "open" . } }
ORDER BY ?id
"""
)

PEOPLE = (
    _PREFIXES
    + """
SELECT ?id ?name ?email ?role
WHERE { ?p a kyudo:Person ; kyudo:personId ?id ; rdfs:label ?name ;
           kyudo:email ?email ; kyudo:role ?role . }
ORDER BY ?id
"""
)

# One finding anywhere in the dataset (bind ?fid to the finding id string).
FINDING_BY_ID = (
    _PREFIXES
    + """
SELECT ?id ?kind ?label ?about ?due ?agent ?source_url ?generated_at ?confidence
       ?source_text ?verification ?task_id
WHERE {"""
    + _FINDING_FIELDS.replace("kyudo:findingId ?id", "kyudo:findingId ?fid")
    + """
    BIND(?fid AS ?id)
    OPTIONAL { ?f prov:wasGeneratedBy ?act . ?act kyudo:taskId ?task_id }
} LIMIT 1
"""
)

# The A2A messages behind a finding: those of its sub-task + those that mention it.
MESSAGE_CHAIN = (
    _PREFIXES
    + """
SELECT DISTINCT ?id ?sender ?recipient ?performative ?task_id ?created_at ?content
WHERE {
    ?m a kyudo:AgentMessage ;
       kyudo:messageId ?id ;
       kyudo:senderName ?sender ;
       kyudo:recipientName ?recipient ;
       kyudo:performative ?performative ;
       kyudo:taskId ?task_id ;
       prov:startedAtTime ?created_at ;
       kyudo:content ?content .
    { ?m kyudo:taskId ?task } UNION { ?m kyudo:concerns ?f }
}
ORDER BY ?created_at
"""
)
