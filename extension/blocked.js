const lines = [
  "Every reel is fifteen seconds you will explain to me later.",
  "You opened Instagram to 'check one thing.' I know. I always know.",
  "Your resume does not have a section called 'Reels Watched'. Go add something real to it.",
  "Close the tab. Open your to-do list. I'm not asking.",
  "There was nothing good on there. I looked. For you.",
];
document.getElementById("line").textContent = lines[Math.floor(Math.random() * lines.length)];
