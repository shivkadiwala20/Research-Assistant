"""RDF namespaces. PROV-O, RDFS and XSD come with rdflib; KYUDO is our own vocabulary."""

from rdflib import Namespace
from rdflib.namespace import PROV, RDF, RDFS, XSD

KYUDO = Namespace("https://example.org/kyudo#")

GROUP_GRAPH = KYUDO["graph/group"]  # long-lived facts: people, projects, open action items

# Finding kind -> RDF class (every finding is also kyudo:Finding and prov:Entity)
KIND_CLASSES = {
    "paper": KYUDO.Paper,
    "issue": KYUDO.Issue,
    "deadline": KYUDO.Deadline,
    "milestone": KYUDO.Milestone,
    "action_item": KYUDO.ActionItem,
}

VERIFICATION = {
    "Verified": KYUDO.Verified,
    "NotChecked": KYUDO.NotChecked,
    "NoSource": KYUDO.NoSource,
}

PREFIXES = {"kyudo": KYUDO, "prov": PROV, "rdf": RDF, "rdfs": RDFS, "xsd": XSD}
