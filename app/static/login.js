const form = document.querySelector("#login-form");
const error = document.querySelector("#login-error");
const button = form.querySelector("button");
form.addEventListener("submit", async (event) => {
  event.preventDefault();
  button.disabled = true;
  error.hidden = true;
  try {
    const response = await fetch("/api/" + form.dataset.mode, {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify(Object.fromEntries(new FormData(form))),
    });
    if (!response.ok) {
      const data = await response.json();
      throw new Error(data.detail || "Не удалось выполнить вход");
    }
    location.assign("/");
  } catch (problem) {
    error.textContent = problem.message;
    error.hidden = false;
    button.disabled = false;
  }
});

