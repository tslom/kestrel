// The look lab's registry: variants per redesign round; verdicts go to app.db (app/looks.py).
// Two axes, each an attribute on <html>, combining freely:
//   LOOKS        colour/type systems     data-look="<id>"    (rounds 1–3)
//   AGENT_STYLES the agent visualizer    data-agents="<id>"  (round 5)
// A vote is stored under the variant's id, prefixed for agents (`agents-orbs`).
// Design: DESIGN.md → Themes Kestrel makes (the look lab). Retired round-1 looks: `git show 914683d:frontend/src/looks/`.
import "./flexoki.css";
import "./amber.css";
import "./accents.css";
import "./map-narrow.css";
import "./lab.css";

// Round 5 made the rooms desk the only desk (plan/Rooms.jsx, plan/desk.css). Round-4 concepts:
// `git show c1423ce:frontend/src/plan/Concepts.jsx`. The agent visualizer is a setting, Orbs default.
export const ROUND = 5;

export const LOOKS = [
  { id: "baseline", name: "Blue (default)",
    question: "Neutral greys, blue accent, system sans, one type and spacing scale." },
  { id: "violet", name: "Violet",
    question: "Violet accent: clear of every status colour." },
  { id: "rose", name: "Rose",
    question: "Rose accent. Close to \"bad\" red: warm without reading as an error?" },
  { id: "amber", name: "Amber",
    question: "Same system with the old orange as the accent." },
  { id: "green", name: "Green",
    question: "Green accent. It shares its hue with \"good\": does a primary button still read as an action?" },
  { id: "map-narrow", name: "Map narrow",
    question: "The map as a fixed 360px column; the console gets the rest of the width." },
  { id: "flexoki", name: "Flexoki (before)",
    question: "The look before round 2: warm paper, orange, mono UI." },
];

// Round 5: the agent visualizer, drawn at what each working tab's (or a replay's) current call touches.
// Orbs first = the default: it draws only while something works.
export const AGENT_STYLES = [
  { id: "orbs", name: "Orbs",
    question: "A glowing orb per agent glides to what it's touching, with a comet trail and a label; a write rings the card it's changing." },
  { id: "off", name: "Off", question: "No agents drawn on the UI." },
];

const by = (list) => (id) => list.find((l) => l.id === id) || list[0];
export const lookById = by(LOOKS);
export const agentsById = by(AGENT_STYLES);
