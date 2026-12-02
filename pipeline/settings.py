"""
ONE RUN'S CHOICES - made once by the command, then passed down.

The pipeline holds them here; each component receives the ones it needs as
plain parameters (m2_spec_auditor.audit(..., agent=, on_outage=)), so a
function's signature shows what it depends on. Nothing sets a variable inside
another module.

    s = Settings.from_args(a)                 # the command's arguments
    case = one_tender.run_one(ref, shared, s)

One choice: with the agents (--agent: the M2 agent, the M3 agent, and
Wikidata for the M2 agent's tool) or the rules alone. One more belongs to
the LLM client and is read there (tools/llm.py): TENDERLENS_OFFLINE=1
(answers from the cache only: python tenderlens.py --offline ...).
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    agent: bool = False       # the agents (M2, M3) read the tender, or the rules alone
    on_outage: str = "stop"   # no model answering: "stop" the run (the next run
    #                           resumes there) or "keep" the rules' result

    @property
    def online(self):
        """May the M2 agent's Wikidata tool look up new names? With the
        agents, and not on an offline replay."""
        from tools import llm
        return self.agent and not llm.offline()

    @classmethod
    def from_args(cls, a, **kw):
        """From a command's arguments (add_args); kw overrides."""
        return cls(agent=a.agent, **kw)


def add_args(ap):
    """The flag every command that runs the system shares."""
    ap.add_argument("--agent", action="store_true",
                    help="with the agents: the M2 agent letters the brand "
                         "names left open (Wikidata among its tools), the "
                         "M3 agent decides the winner's other spellings "
                         "(LLM, Windows)")
