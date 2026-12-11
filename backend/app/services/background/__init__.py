"""
Background media work that runs on its own whenever the server has room for it.

- governor decides how many background jobs run at once from live load and pauses them while
  viewers need the capacity
- triggers starts the passes soon after new files arrive
"""
