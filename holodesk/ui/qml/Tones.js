.pragma library

// Maps a status word (a tone name, job state, notice level or connector state)
// to the theme colour token that represents it: Theme.color[colorKey(word)].
function colorKey(tone) {
    switch (tone) {
    case "accent":
    case "info":
    case "running":
    case "scheduled":
        return "accent_glow";
    case "success":
    case "succeeded":
    case "connected":
        return "success";
    case "warning":
    case "disconnected":
        return "warning";
    case "danger":
    case "error":
    case "failed":
        return "danger";
    default:
        return "text_dim";
    }
}
