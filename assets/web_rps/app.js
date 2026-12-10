// Modified for forest-picnic, 2026-12-10.
// Based on linker-bot/dexterous-hand-rps (Apache-2.0).
// Child-friendly rock-paper-scissors: camera recognises the child's hand,
// the L6 hand answers through the local /api/rps endpoint.

const ROUNDS = 3;
const COUNTDOWN_MS = 900;
const CAPTURE_MS = 2600;
const STABLE_MS = 300;
const RESULT_HOLD_MS = 2600;

const GESTURES = {
    ROCK: { zh: "石头", icon: "✊" },
    PAPER: { zh: "布", icon: "✋" },
    SCISSORS: { zh: "剪刀", icon: "✌️" },
};
const BEATS = { ROCK: "SCISSORS", PAPER: "ROCK", SCISSORS: "PAPER" };
const LOSES_TO = { SCISSORS: "ROCK", ROCK: "PAPER", PAPER: "SCISSORS" };

const API_BASE = (() => {
    const q = new URLSearchParams(window.location.search);
    const raw = q.get("hand") || "http://127.0.0.1:9099";
    return raw.replace(/\/$/, "");
})();

const video = document.getElementById("webcam");
const canvas = document.getElementById("output-canvas");
const ctx = canvas.getContext("2d");
const statusDiv = document.getElementById("status");
const bigText = document.getElementById("big-text");
const subText = document.getElementById("sub-text");
const overlay = document.getElementById("overlay");
const reveal = document.getElementById("reveal");
const childGestureEl = document.getElementById("child-gesture");
const robotGestureEl = document.getElementById("robot-gesture");
const roundDots = document.getElementById("round-dots");

const HAND_CONNECTIONS = [
    [0, 1], [1, 2], [2, 3], [3, 4],
    [0, 5], [5, 6], [6, 7], [7, 8],
    [0, 9], [9, 10], [10, 11], [11, 12],
    [0, 13], [13, 14], [14, 15], [15, 16],
    [0, 17], [17, 18], [18, 19], [19, 20],
    [5, 9], [9, 13], [13, 17], [0, 5], [0, 17],
];

let hands = null;
let camera = null;
let finishedSent = false;
let lastStatusAt = 0;

const state = {
    phase: "boot",          // boot / intro / countdown / capture / reveal / summary / done
    round: 0,
    wins: 0,
    ties: 0,
    losses: 0,
    child: null,
    robot: null,
    candidate: "",
    candidateSince: 0,
    captureStarted: 0,
    resolved: false,
    retries: 0,
};

function sleep(ms) {
    return new Promise((resolve) => setTimeout(resolve, ms));
}

function setStatus(text, warn = false) {
    if (!statusDiv) return;
    const now = performance.now();
    if (!warn && now - lastStatusAt < 1200) return;
    lastStatusAt = now;
    statusDiv.textContent = text;
    statusDiv.classList.toggle("warn", !!warn);
}

function setOverlay(big, sub = "", pop = false) {
    bigText.textContent = big;
    subText.textContent = sub;
    if (pop) {
        bigText.classList.remove("pop");
        void bigText.offsetWidth;
        bigText.classList.add("pop");
    }
}

function buildDots() {
    roundDots.innerHTML = "";
    for (let i = 0; i < ROUNDS; i += 1) {
        const dot = document.createElement("div");
        dot.className = "dot";
        roundDots.appendChild(dot);
    }
}

function updateDots(activeIndex, doneCount) {
    const dots = roundDots.querySelectorAll(".dot");
    dots.forEach((dot, index) => {
        dot.classList.toggle("done", index < doneCount);
        dot.classList.toggle("active", index === activeIndex);
    });
}

function postJson(path, payload) {
    try {
        fetch(path, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(payload),
            keepalive: true,
        }).catch(() => {});
    } catch (error) {
        console.warn(error);
    }
}

function notifyRound(payload) {
    postJson("/api/round", payload);
}

function notifyFinished(reason) {
    if (finishedSent) return;
    finishedSent = true;
    postJson("/api/finished", {
        reason,
        rounds: state.round,
        wins: state.wins,
        ties: state.ties,
        losses: state.losses,
    });
}

async function sendRobotPose(pose) {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 2500);
    try {
        const response = await fetch(`${API_BASE}/api/rps`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ pose }),
            signal: controller.signal,
        });
        const data = await response.json().catch(() => ({}));
        if (!response.ok || data.status !== "success") {
            setStatus("团团的手在休息，屏幕先陪你玩", true);
        }
        return !!response.ok;
    } catch (error) {
        setStatus("团团的手在休息，屏幕先陪你玩", true);
        return false;
    } finally {
        clearTimeout(timer);
    }
}

// ---------------------------------------------------------------- 手势识别
function isThumbOpen(landmarks) {
    const tip = landmarks[4];
    const ip = landmarks[3];
    const mcp = landmarks[5];
    const dist = (a, b) => Math.hypot(a.x - b.x, a.y - b.y);
    return dist(tip, mcp) > dist(ip, mcp) * 1.06;
}

function isFingerOpen(landmarks, tipIdx, pipIdx) {
    return landmarks[tipIdx].y < landmarks[pipIdx].y;
}

function recognize(landmarks) {
    const thumb = isThumbOpen(landmarks);
    const index = isFingerOpen(landmarks, 8, 6);
    const middle = isFingerOpen(landmarks, 12, 10);
    const ring = isFingerOpen(landmarks, 16, 14);
    const pinky = isFingerOpen(landmarks, 20, 18);
    const openCount = [thumb, index, middle, ring, pinky].filter(Boolean).length;

    if (!thumb && !index && !middle && !ring && !pinky) {
        return { name: "ROCK", confidence: 0.9 };
    }
    if (openCount >= 4) {
        return { name: "PAPER", confidence: 0.85 };
    }
    if (index && middle && !ring && !pinky) {
        return { name: "SCISSORS", confidence: 0.8 };
    }
    return { name: "", confidence: 0.0 };
}

function drawHands(results) {
    ctx.clearRect(0, 0, canvas.width, canvas.height);
    const list = results.multiHandLandmarks || [];
    if (!list.length) return;
    for (const landmarks of list) {
        drawConnectors(ctx, landmarks, HAND_CONNECTIONS, {
            color: "rgba(168, 230, 184, 0.55)", lineWidth: 3,
        });
        drawLandmarks(ctx, landmarks, {
            color: "rgba(255, 244, 214, 0.75)", lineWidth: 1, radius: 2,
        });
    }
}

function onResults(results) {
    drawHands(results);
    const list = results.multiHandLandmarks || [];
    if (!list.length) {
        if (state.phase === "capture") setStatus("把手举到镜头前，让团团看看", false);
        return;
    }

    let best = { name: "", confidence: 0 };
    for (const landmarks of list) {
        const found = recognize(landmarks);
        if (found.confidence > best.confidence) best = found;
    }
    if (state.phase !== "capture" || state.resolved) return;

    const now = performance.now();
    if (best.confidence >= 0.7 && best.name) {
        if (best.name !== state.candidate) {
            state.candidate = best.name;
            state.candidateSince = now;
        } else if (now - state.candidateSince >= STABLE_MS) {
            resolveCapture(best.name);
        }
    } else {
        state.candidate = "";
        state.candidateSince = 0;
    }
}

// ---------------------------------------------------------------- 猜拳逻辑
function rollOutcome() {
    const value = Math.random();
    if (value < 0.5) return "win";
    if (value < 0.8) return "tie";
    return "loss";
}

function robotPoseFor(child, outcome) {
    if (outcome === "tie") return child;
    if (outcome === "win") return BEATS[child];
    return LOSES_TO[child];
}

function revealResult(child, robot, outcome) {
    reveal.classList.remove("hidden");
    childGestureEl.textContent = GESTURES[child].icon;
    robotGestureEl.textContent = GESTURES[robot].icon;

    if (outcome === "win") {
        state.wins += 1;
        setOverlay("你赢啦！", "团团为你鼓掌", true);
    } else if (outcome === "tie") {
        state.ties += 1;
        setOverlay("我们一起出的", "再来一次吧", true);
    } else {
        state.losses += 1;
        setOverlay("团团这次赢啦", "下一次一定可以", true);
    }
}

function resolveCapture(child) {
    if (state.phase !== "capture" || state.resolved) return;
    state.resolved = true;
    state.child = child;
    state.phase = "reveal";

    const outcome = rollOutcome();
    const robot = robotPoseFor(child, outcome);
    state.robot = robot;

    revealResult(child, robot, outcome);
    sendRobotPose(robot);
    notifyRound({
        round: state.round,
        child,
        robot,
        outcome,
    });
}

async function playRound(roundNo) {
    state.round = roundNo;
    state.child = null;
    state.robot = null;
    state.candidate = "";
    state.candidateSince = 0;
    state.resolved = false;
    state.retries = 0;
    reveal.classList.add("hidden");
    updateDots(roundNo - 1, roundNo - 1);

    while (state.retries <= 1) {
        setOverlay("准备好", "把手举到镜头前", true);
        setStatus("正在等你的手", false);
        await sleep(COUNTDOWN_MS);

        for (const count of ["3", "2", "1"]) {
            setOverlay(count, "石头 · 剪刀 · 布", true);
            await sleep(COUNTDOWN_MS);
        }

        setOverlay("出拳！", "保持一下下", true);
        state.phase = "capture";
        state.captureStarted = performance.now();
        state.candidate = "";
        state.candidateSince = 0;

        const deadline = performance.now() + CAPTURE_MS;
        while (performance.now() < deadline && !state.resolved) {
            await sleep(60);
        }

        if (state.resolved) break;
        state.phase = "reveal";
        state.retries += 1;
        if (state.retries <= 1) {
            setOverlay("我没看清", "我们再来一次", true);
            setStatus("这次没看清手势", true);
            await sleep(1200);
        }
    }

    if (!state.resolved) {
        state.phase = "reveal";
        setOverlay("这一次先看看", "下一回再一起出", true);
        await sleep(1600);
        reveal.classList.add("hidden");
        return;
    }

    updateDots(roundNo - 1, roundNo);
    await sleep(RESULT_HOLD_MS);
    reveal.classList.add("hidden");
}

async function startGame() {
    state.phase = "intro";
    buildDots();
    setOverlay("和团团猜拳", "把手举到镜头前，我们一起玩");
    await sleep(1800);

    for (let round = 1; round <= ROUNDS; round += 1) {
        await playRound(round);
    }

    state.phase = "summary";
    const all = state.wins + state.ties + state.losses;
    if (all === 0) {
        setOverlay("谢谢你陪团团", "下次我们再一起玩", true);
    } else {
        setOverlay(
            "今天玩得真好",
            `你赢了 ${state.wins} 次，平了 ${state.ties} 次`,
            true,
        );
    }
    notifyFinished("complete");
    await sleep(1600);
    state.phase = "done";
}

// ---------------------------------------------------------------- 摄像头
function setupCanvas() {
    if (!video.videoWidth || !video.videoHeight) return;
    canvas.width = video.videoWidth;
    canvas.height = video.videoHeight;
}

async function startCamera() {
    setStatus("正在打开摄像头", false);
    const stream = await navigator.mediaDevices.getUserMedia({
        video: { width: 640, height: 480, facingMode: "user" },
        audio: false,
    });
    video.srcObject = stream;
    await new Promise((resolve) => {
        if (video.readyState >= 2) { resolve(); return; }
        video.onloadedmetadata = resolve;
    });
    setupCanvas();
    if (!camera) {
        camera = new Camera(video, {
            onFrame: async () => {
                if (hands) await hands.send({ image: video });
            },
            width: 640,
            height: 480,
        });
    }
    await camera.start();
    setStatus("摄像头准备好了", false);
    setTimeout(() => statusDiv.classList.add("hidden"), 1600);
}

async function initHands() {
    hands = new Hands({
        locateFile: (file) => `libs/mediapipe/hands/${file}`,
    });
    await hands.setOptions({
        maxNumHands: 1,
        modelComplexity: 1,
        minDetectionConfidence: 0.55,
        minTrackingConfidence: 0.55,
    });
    hands.onResults(onResults);
}

async function failFriendly(reason) {
    state.phase = "done";
    setOverlay("摄像头今天没准备好", "我们先休息一下", true);
    setStatus(reason || "摄像头不可用", true);
    notifyFinished("camera_unavailable");
    await sleep(4000);
}

async function bootstrap() {
    try {
        await initHands();
    } catch (error) {
        await failFriendly("模型加载失败");
        return;
    }
    try {
        await startCamera();
    } catch (error) {
        await failFriendly("摄像头启动失败");
        return;
    }
    await startGame();
}

// 供自动化验收使用：在 capture 阶段直接指定孩子手势。
window.__rpsTest = {
    forceGesture(name) {
        if (!GESTURES[name] || state.phase !== "capture" || state.resolved) return false;
        resolveCapture(name);
        return true;
    },
    snapshot() {
        return {
            phase: state.phase,
            round: state.round,
            wins: state.wins,
            ties: state.ties,
            losses: state.losses,
            finishedSent,
        };
    },
    finish(reason) {
        notifyFinished(reason || "test");
    },
};

window.addEventListener("load", () => {
    setTimeout(() => { bootstrap(); }, 350);
});
