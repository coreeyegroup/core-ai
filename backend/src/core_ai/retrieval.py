"""Project-scoped lexical evidence from the same immutable source revision."""
from . import db


def search(project_id, query, *, limit, excerpt_chars, conn=None, websearch=False):
    parser = 'websearch_to_tsquery' if websearch else 'plainto_tsquery'
    sql = f"""SELECT d.id,d.version,v.title,left(v.content,%s) AS excerpt,
              char_length(v.content)>%s AS truncated,
              ts_rank(search.text,q.term) AS relevance
        FROM documents d JOIN document_versions v ON v.document_id=d.id AND v.version=d.version
        CROSS JOIN LATERAL (SELECT {parser}('simple',%s) AS term) q
        CROSS JOIN LATERAL (SELECT to_tsvector('simple',v.title||' '||v.content) AS text) search
        WHERE d.project_id=%s AND v.project_id=d.project_id AND d.enabled AND search.text @@ q.term
        ORDER BY relevance DESC,d.id LIMIT %s"""
    params = (excerpt_chars,excerpt_chars,query,project_id,limit)
    return conn.execute(sql,params).fetchall() if conn else db.query(sql,params)


def evidence(rows):
    return {'method':'lexical', 'sources':[str(row['id']) for row in rows],
            'source_versions':{str(row['id']):row['version'] for row in rows},
            'source_excerpts':{str(row['id']):{'characters':len(row['excerpt']), 'truncated':row['truncated']} for row in rows}}
