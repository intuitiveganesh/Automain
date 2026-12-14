// Local line icons. No fonts, CDNs or asset requests are required.
const paths = {
  "logo": "M2 10v4M6 6v12M10 3v18M14 8v8M18 5v14M22 10v4",
  "inbox": "M3 14l3-10h12l3 10v6H3zM3 14h6l1 2h4l1-2h6",
  "agents": "M6 6h12q3 0 3 3v9q0 2-2 2H5q-2 0-2-2V9q0-3 3-3M12 6V2M8 11v2m8-2v2M1 12h2m18 0h2M9 16h6",
  "usage": "M4 20V9m8 11V4m8 16v-7",
  "plus": "M12 5v14M5 12h14",
  "time": "M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0M12 7v5l3 2",
  "check": "m5 12 4 4L19 6",
  "search": "M17 10A7 7 0 1 1 3 10a7 7 0 1 1 14 0M15 15l6 6",
  "close": "M6 6l12 12M6 18 18 6",
  "star": "M10 3Q10 12 2 13Q10 13 10 21Q10 13 18 13Q10 12 10 3M19 2v6m-3-3h6",
  "person": "M16 8a4 4 0 1 1-8 0 4 4 0 1 1 8 0M4 21v-2a5 5 0 0 1 5-5h6a5 5 0 0 1 5 5v2",
  "phone": "M5 3h4l1 5-2 2q2 4 6 6l2-2 5 1v4q0 2-2 2A17 17 0 0 1 3 5q0-2 2-2",
  "school": "M1 9l11-5 11 5-11 5zM5 11v6q7 6 14 0v-6m3-1v7",
  "building": "M3 20h18M5 20V4h14v16M9 8h1m4 0h1m-6 4h1m4 0h1m-5 8v-4h4v4",
  "settings": "M3 7h6m4 0h8M3 17h10m4 0h4M13 7a2 2 0 1 1-4 0 2 2 0 1 1 4 0m4 10a2 2 0 1 1-4 0 2 2 0 1 1 4 0"
};

function icon(name) {
  return `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.85"
    stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
    <path d="${paths[name]}"/></svg>`;
}
