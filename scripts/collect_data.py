"""
collect_data.py
Collecte d'articles depuis PubMed, Semantic Scholar, ou insère des données de démonstration.
Usage :
    python collect_data.py --source seed          # 500 articles fictifs
    python collect_data.py --source pubmed --query "deep learning" --max 300
    python collect_data.py --source s2     --query "genomics" --max 100
"""

import argparse, time, logging, os, random
from datetime import datetime
from xml.etree import ElementTree as ET

import requests
from pymongo import MongoClient, UpdateOne

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger(__name__)

MONGO_URI = os.environ.get("MONGO_URI", "mongodb://localhost:27017/")
col = MongoClient(MONGO_URI)["biomedical_corpus"]["articles"]

# ── Domaines ────────────────────────────────────────────────────
DOMAINS = {
    "Oncologie":      ["cancer","tumor","oncol","carcinoma","leukemia","lymphoma","melanoma"],
    "Cardiologie":    ["heart","cardiac","cardiovasc","coronary","hypertens","myocard"],
    "Neurologie":     ["brain","neural","neurol","alzheimer","parkinson","stroke","dementia"],
    "Infectiologie":  ["infect","virus","bacteria","covid","hiv","tuberculosis","pathogen"],
    "Génomique":      ["genome","genomic","sequencing","dna","rna","gene express","variant"],
    "Pharmacologie":  ["drug","pharmac","therapy","treatment","clinical trial","dose"],
    "Immunologie":    ["immune","immunol","antibody","vaccine","inflamm","cytokine"],
    "Bioinformatique":["bioinformat","machine learning","deep learning","algorithm","neural network"],
    "Diabétologie":   ["diabetes","insulin","glucose","metabolic","obesity","glyc"],
    "Radiologie":     ["imaging","mri","ct scan","radiolog","ultrasound","pet scan"],
}

def infer_domain(title, abstract):
    text = (title + " " + abstract).lower()
    for dom, kws in DOMAINS.items():
        if any(k in text for k in kws):
            return dom
    return "Autre"

# ── PubMed ──────────────────────────────────────────────────────
class PubMed:
    BASE = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"

    def search_ids(self, query, n):
        r = requests.get(f"{self.BASE}/esearch.fcgi",
            params={"db":"pubmed","term":query,"retmax":n,"retmode":"json","sort":"relevance"},
            timeout=30)
        r.raise_for_status()
        return r.json()["esearchresult"]["idlist"]

    def fetch(self, ids):
        r = requests.get(f"{self.BASE}/efetch.fcgi",
            params={"db":"pubmed","id":",".join(ids),"retmode":"xml"}, timeout=60)
        r.raise_for_status()
        docs = []
        for art in ET.fromstring(r.text).findall(".//PubmedArticle"):
            try:
                med = art.find("MedlineCitation"); a = med.find("Article")
                title    = (a.findtext("ArticleTitle") or "").strip()
                abstract = (a.find("Abstract/AbstractText") or type('',(),{'text':''})()).text or ""
                authors  = [f"{au.findtext('LastName','')} {au.findtext('ForeName','')}".strip()
                            for au in a.findall("AuthorList/Author") if au.findtext("LastName")]
                journal  = a.findtext("Journal/Title","")
                doi      = next((x.text for x in art.findall(".//ArticleId") if x.get("IdType")=="doi"), "")
                pmid     = med.findtext("PMID","")
                pd       = a.find("Journal/JournalIssue/PubDate")
                year     = int(pd.findtext("Year","0")) if pd is not None else None
                docs.append({"pmid": pmid, "title": title, "authors": authors,
                    "abstract": abstract, "doi": doi, "journal": journal, "year": year,
                    "source": "PubMed", "domain": infer_domain(title, abstract),
                    "collected_at": datetime.utcnow().isoformat()})
            except: pass
        return docs

    def collect(self, query, max_n):
        log.info(f"[PubMed] query='{query}' max={max_n}")
        ids = self.search_ids(query, max_n)
        log.info(f"[PubMed] {len(ids)} IDs trouvés")
        total = 0
        for i in range(0, len(ids), 50):
            docs = self.fetch(ids[i:i+50])
            if docs:
                ops = [UpdateOne({"pmid":d["pmid"]},{"$setOnInsert":d},upsert=True) for d in docs if d["pmid"]]
                total += col.bulk_write(ops, ordered=False).upserted_count
            time.sleep(0.4)
        log.info(f"[PubMed] +{total} nouveaux articles"); return total

# ── Semantic Scholar ─────────────────────────────────────────────
class SemanticScholar:
    def collect(self, query, max_n):
        log.info(f"[S2] query='{query}' max={max_n}")
        r = requests.get("https://api.semanticscholar.org/graph/v1/paper/search",
            params={"query":query,"limit":min(max_n,100),
                    "fields":"title,authors,abstract,year,journal,externalIds"},
            timeout=30)
        r.raise_for_status()
        docs = []
        for p in r.json().get("data",[]):
            t = p.get("title",""); ab = p.get("abstract","") or ""
            docs.append({
                "s2_id":   p.get("paperId",""),
                "title":   t, "authors": [a["name"] for a in (p.get("authors") or [])],
                "abstract": ab, "doi": (p.get("externalIds") or {}).get("DOI",""),
                "journal": ((p.get("journal") or {}).get("name","") if isinstance(p.get("journal"),dict) else ""),
                "year":    p.get("year"),
                "source":  "SemanticScholar", "domain": infer_domain(t, ab),
                "collected_at": datetime.utcnow().isoformat()
            })
        ops = [UpdateOne({"s2_id":d["s2_id"]},{"$setOnInsert":d},upsert=True) for d in docs if d["s2_id"]]
        inserted = col.bulk_write(ops, ordered=False).upserted_count if ops else 0
        log.info(f"[S2] +{inserted} articles"); return inserted

# ── Seed data ───────────────────────────────────────────────────
def seed(n=500):
    JOURNALS = ["Nature Medicine","The Lancet","NEJM","JAMA","BMJ",
                "Cell","Science","PLOS Medicine","Bioinformatics","Genome Research",
                "Nature Genetics","Nucleic Acids Research","Radiology","Gut","Brain"]
    SOURCES  = ["PubMed","SemanticScholar","PMC"]
    DOM_LIST = list(DOMAINS.keys()) + ["Autre"]
    docs = []
    for i in range(1, n+1):
        yr  = random.randint(2010, 2024)
        dom = random.choice(DOM_LIST)
        docs.append({
            "pmid": f"SEED{i:05d}",
            "title": f"Advances in {dom.lower()}: a systematic review #{i}",
            "authors": [f"Martin A", f"Dupont B", f"Benali C"][:random.randint(1,3)],
            "abstract": f"Background: {dom} remains an active research field. Methods: systematic review. Results: significant progress observed.",
            "doi": f"10.1000/seed.{i:05d}",
            "journal": random.choice(JOURNALS),
            "year": yr,
            "source": random.choice(SOURCES),
            "domain": dom,
            "collected_at": datetime.utcnow().isoformat()
        })
    ops = [UpdateOne({"pmid":d["pmid"]},{"$setOnInsert":d},upsert=True) for d in docs]
    ins = col.bulk_write(ops, ordered=False).upserted_count
    log.info(f"[Seed] {ins} articles insérés")

if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--source", choices=["pubmed","s2","all","seed"], default="seed")
    p.add_argument("--query",  default="machine learning biomedical")
    p.add_argument("--max",    type=int, default=300)
    args = p.parse_args()

    # Indexes
    col.create_index([("title","text"),("abstract","text")])
    col.create_index("year"); col.create_index("domain")
    try: col.create_index("pmid", unique=True, sparse=True)
    except: pass
    try: col.create_index("s2_id", unique=True, sparse=True)
    except: pass

    if   args.source == "seed":   seed(500)
    elif args.source == "pubmed": PubMed().collect(args.query, args.max)
    elif args.source == "s2":     SemanticScholar().collect(args.query, args.max)
    elif args.source == "all":
        PubMed().collect(args.query, args.max)
        SemanticScholar().collect(args.query, args.max//2)

    print(f"\n✅ Total en base : {col.count_documents({})} articles")
