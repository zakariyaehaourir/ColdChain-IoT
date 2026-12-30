const menuToggle = document.querySelector(".menu-toggle");
if (menuToggle) {
    const navigation = document.getElementById("main-nav");
    document.documentElement.classList.add("js");
    menuToggle.addEventListener("click", () => {
        const open = menuToggle.getAttribute("aria-expanded") !== "true";
        menuToggle.setAttribute("aria-expanded", String(open));
        navigation.classList.toggle("is-open", open);
    });
}
