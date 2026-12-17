"""parse_efetch must take the DOI/PMCID of the article itself, never one from its reference list."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / ".agents/skills/biomedical-evidence-verifier/scripts"))
import pubmed_rtv as P  # noqa: E402

XML = """<PubmedArticleSet><PubmedArticle>
<MedlineCitation><PMID>111</PMID><Article><ArticleTitle>Own title</ArticleTitle>
<Journal><Title>J</Title><JournalIssue><PubDate><Year>2020</Year></PubDate></JournalIssue></Journal>
<Abstract><AbstractText>Text.</AbstractText></Abstract></Article></MedlineCitation>
<PubmedData>
 <ArticleIdList>
  <ArticleId IdType="pubmed">111</ArticleId>
  <ArticleId IdType="doi">10.1000/own</ArticleId>
  <ArticleId IdType="pmc">PMC111</ArticleId>
 </ArticleIdList>
 <ReferenceList><Reference><Citation>Other paper.</Citation>
  <ArticleIdList><ArticleId IdType="doi">10.9999/cited</ArticleId><ArticleId IdType="pmc">PMC999</ArticleId></ArticleIdList>
 </Reference></ReferenceList>
</PubmedData></PubmedArticle></PubmedArticleSet>"""


def test_ids_come_from_the_article_not_its_references():
    r = P.parse_efetch(XML)[0]
    assert r["doi"] == "10.1000/own"
    assert r["pmcid"] == "PMC111"


def test_missing_ids_are_none_not_a_reference():
    xml = XML.replace('<ArticleId IdType="doi">10.1000/own</ArticleId>', "").replace(
        '<ArticleId IdType="pmc">PMC111</ArticleId>', "")
    r = P.parse_efetch(xml)[0]
    assert r["doi"] is None and r["pmcid"] is None
