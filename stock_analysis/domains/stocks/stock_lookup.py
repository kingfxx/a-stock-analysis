"""Read-only name lookup over local stock identities and current market members."""

from stock_analysis.domains.stocks.identity import stock_identity


def lookup_stocks(db, query):
    if not isinstance(query, str) or not query.strip() or len(query) > 80:
        raise ValueError('请输入股票名称或代码（最多 80 个字符）')
    query = query.strip()
    try:
        exchange, code = stock_identity(query)
        return [{'exchange': exchange, 'code': code}]
    except ValueError:
        if query.isascii() and query.isdigit():
            raise ValueError('请输入 A 股六位代码或港股五位代码')
    with db.connection() as conn:
        rows = conn.execute(
            "SELECT exchange,code,name FROM instruments WHERE name IS NOT NULL "
            "UNION ALL SELECT CASE WHEN stock_code LIKE '6%' THEN 'sh' ELSE 'sz' END,stock_code,name "
            "FROM sw_memberships WHERE import_id=(SELECT member_import_id FROM sw_imports ORDER BY id DESC LIMIT 1)"
        ).fetchall()
    matches = {}
    for row in rows:
        if query.casefold() in (row['name'] or '').casefold():
            matches.setdefault((row['exchange'], row['code']), dict(row))
    exact = [row for row in matches.values() if row['name'].casefold() == query.casefold()]
    return sorted(exact or matches.values(), key=lambda row: (row['name'], row['code']))[:21]
