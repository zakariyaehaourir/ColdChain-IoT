import * as THREE from "../vendor/three/three.module.min.js";

function createFridgeRenderer() {
    const renderer = new THREE.WebGLRenderer({ alpha: true, antialias: true });
    renderer.setSize(350, 350);
    renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));

    const scene = new THREE.Scene();
    const camera = new THREE.OrthographicCamera(-1.65, 1.65, 1.65, -1.65, 0.1, 30);
    camera.position.set(0, 1.5, 7);
    camera.lookAt(0, 0, 0);

    scene.add(new THREE.HemisphereLight(0xf5fcff, 0x798993, 2.2));
    const key = new THREE.DirectionalLight(0xffffff, 2.4);
    key.position.set(-3, 5, 5);
    scene.add(key);

    const fridge = new THREE.Group();
    scene.add(fridge);
    function box(size, position, color, metalness = 0.15) {
        const mesh = new THREE.Mesh(
            new THREE.BoxGeometry(...size),
            new THREE.MeshStandardMaterial({ color, metalness, roughness: 0.42 }),
        );
        mesh.position.set(...position);
        fridge.add(mesh);
        return mesh;
    }

    box([1.35, 2.55, 1.18], [0, 0, 0], 0xa9bbc6);
    box([1.28, 0.77, 0.14], [0, 0.86, 0.62], 0xe1eef5);
    box([1.28, 1.62, 0.14], [0, -0.38, 0.62], 0xe1eef5);
    box([0.075, 0.29, 0.12], [-0.49, 0.69, 0.75], 0x394d5b);
    box([0.075, 0.40, 0.12], [-0.49, 0.11, 0.75], 0x394d5b);
    box([0.34, 0.16, 0.035], [0.27, 0.99, 0.71], 0x152f41);
    box([0.18, 0.027, 0.017], [0.27, 0.99, 0.735], 0x27afbd);
    for (const x of [-0.50, 0.50]) {
        for (const z of [-0.42, 0.42]) box([0.17, 0.13, 0.18], [x, -1.3, z], 0x354854);
    }
    return (context, angle) => {
        fridge.rotation.y = angle;
        renderer.render(scene, camera);
        context.clearRect(0, 0, context.canvas.width, context.canvas.height);
        context.drawImage(renderer.domElement, 0, 0, context.canvas.width, context.canvas.height);
    };
}

const dashboard = document.getElementById("dashboard-live");
if (dashboard) {
    try {
        const renderFridge = createFridgeRenderer();
        function showModels() {
            for (const stage of dashboard.querySelectorAll("[data-model]")) {
                if (stage.querySelector("canvas")) continue;
                const canvas = document.createElement("canvas");
                canvas.width = canvas.height = 700;
                canvas.setAttribute("aria-hidden", "true");
                const context = canvas.getContext("2d");
                if (!context) continue;
                let angle = -0.37;
                renderFridge(context, angle);
                stage.prepend(canvas);
                stage.classList.add("has-model");
                const button = stage.querySelector(".rotate-fridge");
                button.hidden = false;
                button.addEventListener("click", () => {
                    angle += Math.PI / 4;
                    renderFridge(context, angle);
                });
            }
        }
        showModels();
        dashboard.addEventListener("metrics:updated", showModels);
    } catch {
        // The styled fallback remains visible when WebGL is unavailable.
    }
}
