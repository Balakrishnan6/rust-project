const taskList = document.querySelector("#task-list");
const taskForm = document.querySelector("#task-form");
const filterStatus = document.querySelector("#filter-status");
const formMessage = document.querySelector("#form-message");
let tasks = [];

document.querySelector("#today").textContent = new Intl.DateTimeFormat("en", {
  weekday: "short",
  month: "short",
  day: "numeric",
}).format(new Date());

async function request(path, options = {}) {
  const response = await fetch(path, {
    ...options,
    headers: { "Content-Type": "application/json", ...options.headers },
  });
  if (!response.ok) {
    let message = `Request failed (${response.status})`;
    try {
      const error = await response.json();
      if (error.error) message = error.error;
    } catch {
      // Keep the HTTP status message when the server response isn't JSON.
    }
    throw new Error(message);
  }
  return response.status === 204 ? null : response.json();
}

function render() {
  const total = tasks.length;
  const done = tasks.filter((task) => task.status === "Done").length;
  const completedHours = tasks.reduce((sum, task) => sum + Number(task.completed_hours || 0), 0);
  const estimatedHours = tasks.reduce((sum, task) => sum + Number(task.estimated_hours || 0), 0);
  const progress = estimatedHours > 0 ? Math.min(100, Math.round((completedHours / estimatedHours) * 100)) : 0;

  document.querySelector("#total-tasks").textContent = total;
  document.querySelector("#completed-tasks").textContent = done;
  document.querySelector("#completed-hours").textContent = formatHours(completedHours);
  document.querySelector("#estimated-hours").textContent = formatHours(estimatedHours);
  document.querySelector("#hours-progress").style.width = `${progress}%`;
  document.querySelector("#hours-caption").textContent = `${progress}% of estimated work`;

  const visibleTasks = filterStatus.value === "All"
    ? tasks
    : tasks.filter((task) => task.status === filterStatus.value);
  document.querySelector("#task-count").textContent = visibleTasks.length;
  taskList.replaceChildren();

  if (visibleTasks.length === 0) {
    const empty = document.createElement("div");
    empty.className = "empty-state";
    const title = document.createElement("strong");
    title.textContent = filterStatus.value === "All" ? "Nothing on your list yet" : "No tasks in this view";
    const message = document.createElement("span");
    message.textContent = filterStatus.value === "All" ? "Add a task to get your work moving." : "Try another filter or update a task's status.";
    empty.append(title, message);
    taskList.append(empty);
    return;
  }

  for (const task of visibleTasks) taskList.append(createTaskCard(task));
}

function createTaskCard(task) {
  const card = document.createElement("article");
  card.className = "task-card";

  const main = document.createElement("div");
  main.className = "task-main";
  const title = document.createElement("h3");
  title.className = "task-title";
  title.textContent = task.title;
  main.append(title);
  if (task.description) {
    const description = document.createElement("p");
    description.className = "task-description";
    description.textContent = task.description;
    main.append(description);
  }

  const meta = document.createElement("div");
  meta.className = "task-meta";
  const status = document.createElement("select");
  status.className = "status-select";
  status.setAttribute("aria-label", `Status for ${task.title}`);
  status.dataset.status = task.status;
  for (const value of ["Todo", "In progress", "Done"]) {
    const option = document.createElement("option");
    option.value = value;
    option.textContent = value === "Todo" ? "To do" : value;
    option.selected = task.status === value;
    status.append(option);
  }
  status.addEventListener("change", () => updateTask(task.id, { status: status.value }));
  const hours = document.createElement("span");
  hours.className = "task-hours";
  hours.textContent = `${formatHours(Number(task.completed_hours || 0))} / ${formatHours(Number(task.estimated_hours || 0))} hrs`;
  meta.append(status, hours);
  main.append(meta);

  const controls = document.createElement("div");
  controls.className = "task-controls";
  const loggedHours = document.createElement("input");
  loggedHours.className = "hours-input";
  loggedHours.type = "number";
  loggedHours.min = "0";
  loggedHours.step = "0.5";
  loggedHours.value = Number(task.completed_hours || 0);
  loggedHours.setAttribute("aria-label", `Hours done for ${task.title}`);
  loggedHours.title = "Update completed hours";
  loggedHours.addEventListener("change", () => {
    const value = Number(loggedHours.value);
    if (!Number.isFinite(value) || value < 0) {
      loggedHours.value = Number(task.completed_hours || 0);
      return;
    }
    updateTask(task.id, { completed_hours: value });
  });

  const remove = document.createElement("button");
  remove.className = "delete-button";
  remove.type = "button";
  remove.textContent = "×";
  remove.setAttribute("aria-label", `Delete ${task.title}`);
  remove.addEventListener("click", () => deleteTask(task.id));
  controls.append(loggedHours, remove);
  card.append(main, controls);
  return card;
}

function formatHours(hours) {
  return Number.isInteger(hours) ? String(hours) : hours.toFixed(1);
}

async function loadTasks() {
  try {
    tasks = await request("/api/tasks");
    render();
  } catch (error) {
    taskList.replaceChildren();
    const message = document.createElement("p");
    message.className = "empty-state";
    message.textContent = `Couldn't load tasks: ${error.message}`;
    taskList.append(message);
  }
}

async function updateTask(id, changes) {
  try {
    const updated = await request(`/api/tasks/${encodeURIComponent(id)}`, {
      method: "PATCH",
      body: JSON.stringify(changes),
    });
    tasks = tasks.map((task) => task.id === id ? updated : task);
    render();
  } catch (error) {
    window.alert(`Couldn't update task: ${error.message}`);
    await loadTasks();
  }
}

async function deleteTask(id) {
  try {
    await request(`/api/tasks/${encodeURIComponent(id)}`, { method: "DELETE" });
    tasks = tasks.filter((task) => task.id !== id);
    render();
  } catch (error) {
    window.alert(`Couldn't delete task: ${error.message}`);
  }
}

taskForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  formMessage.textContent = "";
  const formData = new FormData(taskForm);
  const payload = {
    title: formData.get("title"),
    description: formData.get("description"),
    estimated_hours: Number(formData.get("estimated_hours")),
    completed_hours: Number(formData.get("completed_hours")),
  };
  try {
    const created = await request("/api/tasks", {
      method: "POST",
      body: JSON.stringify(payload),
    });
    tasks.unshift(created);
    filterStatus.value = "All";
    taskForm.reset();
    document.querySelector("#estimated").value = "1";
    document.querySelector("#logged").value = "0";
    render();
  } catch (error) {
    formMessage.textContent = error.message;
  }
});

filterStatus.addEventListener("change", render);
loadTasks();
