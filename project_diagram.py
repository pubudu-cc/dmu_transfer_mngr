from graphviz import Digraph

# Create a directed graph
dot = Digraph(comment="Django Project Flow", format="png")
dot.attr(rankdir="LR", size="8")

# Frontend
dot.node(
    "Frontend",
    "Frontend (Vue in index.html)",
    shape="box",
    style="filled",
    color="lightblue",
)

# Backend layers
dot.node(
    "URLs", "urls.py\n(Project + App)", shape="box", style="filled", color="lightyellow"
)
dot.node(
    "Views",
    "views.py\n(API Endpoints)",
    shape="box",
    style="filled",
    color="lightyellow",
)
dot.node(
    "Services",
    "services.py\n(DataTransferService)",
    shape="box",
    style="filled",
    color="lightyellow",
)
dot.node(
    "Models",
    "models.py\n(TransferJob)",
    shape="box",
    style="filled",
    color="lightyellow",
)

# Databases
dot.node(
    "DefaultDB",
    "Default DB (db.sqlite3)\nStores job logs, users, etc.",
    shape="cylinder",
    style="filled",
    color="lightgrey",
)
dot.node(
    "ExternalDB",
    "External DB\n(source of tables & data)",
    shape="cylinder",
    style="filled",
    color="lightgrey",
)

# Flow connections
dot.edge("Frontend", "URLs", label="HTTP request (/api/...)")
dot.edge("URLs", "Views", label="Route")
dot.edge("Views", "Services", label="Call business logic")
dot.edge("Services", "ExternalDB", label="Read data")
dot.edge("Services", "Models", label="Update job status")
dot.edge("Models", "DefaultDB", label="Save logs")
dot.edge("Services", "Views", label="Return result")
dot.edge("Views", "Frontend", label="JSON response\n(success/fail)")


# Render the diagram
file_path = "django_project_flow"
dot.render(file_path)

file_path + ".png"
