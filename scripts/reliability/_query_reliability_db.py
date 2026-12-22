import psycopg

conn = psycopg.connect("postgresql://agentsuite:agentsuite@localhost:5432/nalvis")
cur = conn.cursor()
cur.execute(
    "SELECT op, left(intent, 100) FROM actions WHERE intent LIKE %s ORDER BY op DESC LIMIT 5",
    ("%/v2%",),
)
print("v2 actions", cur.fetchall())
cur.execute(
    "SELECT ref, status FROM temporal_outbox WHERE status != 'done' ORDER BY created DESC LIMIT 8"
)
print("pending outbox", cur.fetchall())
conn.close()