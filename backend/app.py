"""
Projet 6 – EIDM : Application Cloud pour l'Exploration d'un Corpus Biomédical
Backend Flask + MongoDB
"""

from flask import Flask, jsonify, request
from flask_cors import CORS
from pymongo import MongoClient
from datetime import datetime
import os, logging

app = Flask(__name__)
CORS(app)
logging.basicConfig(level=logging.INFO)

MONGO_URI = os.environ.get("MONGO_URI", "mongodb://localhost:27017/")
client = MongoClient(MONGO_URI)
db  = client["biomedical_corpus"]
col = db["articles"]

@app.route("/api/health")
def health():
    return jsonify({"status": "ok", "ts": datetime.utcnow().isoformat()})

@app.route("/api/articles")
def get_articles():
    page  = int(request.args.get("page", 1))
    limit = int(request.args.get("limit", 20))
    filt  = {}
    if request.args.get("domain"): filt["domain"] = request.args["domain"]
    if request.args.get("year"):   filt["year"]   = int(request.args["year"])
    if request.args.get("q"):      filt["$text"]  = {"$search": request.args["q"]}

    total    = col.count_documents(filt)
    articles = list(col.find(filt, {"_id": 0})
                       .sort("year", -1)
                       .skip((page-1)*limit).limit(limit))
    return jsonify({"total": total, "page": page,
                    "pages": (total+limit-1)//limit, "articles": articles})

@app.route("/api/stats/overview")
def overview():
    years = [y for y in col.distinct("year") if y]
    sources = list(col.aggregate([
        {"$group": {"_id": "$source", "count": {"$sum": 1}}},
        {"$sort": {"count": -1}}]))
    return jsonify({
        "total_articles": col.count_documents({}),
        "total_domains":  len(col.distinct("domain")),
        "year_min": min(years) if years else None,
        "year_max": max(years) if years else None,
        "sources": [{"source": s["_id"], "count": s["count"]} for s in sources]
    })

@app.route("/api/stats/by_year")
def by_year():
    data = list(col.aggregate([
        {"$group": {"_id": "$year", "count": {"$sum": 1}}},
        {"$sort": {"_id": 1}}]))
    return jsonify([{"year": d["_id"], "count": d["count"]} for d in data if d["_id"]])

@app.route("/api/stats/by_domain")
def by_domain():
    data = list(col.aggregate([
        {"$group": {"_id": "$domain", "count": {"$sum": 1}}},
        {"$sort": {"count": -1}}, {"$limit": 12}]))
    return jsonify([{"domain": d["_id"], "count": d["count"]} for d in data if d["_id"]])

@app.route("/api/stats/by_journal")
def by_journal():
    data = list(col.aggregate([
        {"$group": {"_id": "$journal", "count": {"$sum": 1}}},
        {"$sort": {"count": -1}}, {"$limit": 10}]))
    return jsonify([{"journal": d["_id"], "count": d["count"]} for d in data if d["_id"]])

@app.route("/api/stats/growth")
def growth():
    data = list(col.aggregate([
        {"$group": {"_id": "$year", "count": {"$sum": 1}}},
        {"$sort": {"_id": 1}}]))
    cum, res = 0, []
    for d in data:
        if d["_id"]: cum += d["count"]; res.append({"year": d["_id"], "new": d["count"], "cumulative": cum})
    return jsonify(res)

@app.route("/api/domains")
def domains():
    return jsonify(sorted([d for d in col.distinct("domain") if d]))

@app.route("/api/years")
def years_route():
    return jsonify(sorted([y for y in col.distinct("year") if y], reverse=True))

if __name__ == "__main__":
    col.create_index([("title", "text"), ("abstract", "text")])
    col.create_index("year");  col.create_index("domain")
    app.run(host="0.0.0.0", port=5000, debug=False)
