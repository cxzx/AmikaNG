import sqlite3
db = r"C:\Users\Terry\DoubaoWork\AmikaTest\team\runtime\memindex.db"
c = sqlite3.connect(db)
print("terms total", c.execute("select count(*) from terms").fetchone())
print("term 特惠", c.execute("select count(*) from terms where term=?", ("特惠",)).fetchone())
print("sample", c.execute("select term,tf from terms limit 5").fetchall())
print("chunks sample", c.execute("select substr(body,1,60) from chunks limit 3").fetchall())
sql = "select t.term,t.chunk_id from terms t where t.term in (?,?)"
print("query rows", c.execute(sql, ("特惠", "折扣")).fetchall()[:3])
print("tables", c.execute("select name from sqlite_master where type='table'").fetchall())