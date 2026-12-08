(() => {
  const copyInvite = document.querySelector("[data-invite-link]");
  if (copyInvite) {
    const link = new URL(copyInvite.dataset.inviteLink, window.location.origin).href;
    const status = document.querySelector("[data-invite-status]");
    const manual = document.querySelector("[data-invite-fallback]");
    const showManualCopy = () => {
      const input = manual.querySelector("input");
      input.value = link;
      manual.hidden = false;
      input.focus();
      input.select();
      status.textContent = "Select and copy the link above.";
    };
    copyInvite.addEventListener("click", async () => {
      try {
        await navigator.clipboard.writeText(link);
        status.textContent = "Invite link copied.";
      } catch {
        showManualCopy();
      }
    });
    const share = document.querySelector("[data-invite-share]");
    if (share && navigator.share) {
      share.hidden = false;
      share.addEventListener("click", async () => {
        try {
          await navigator.share({ title: "RoomieSync Hyderabad beta", url: link });
        } catch (error) {
          if (error.name !== "AbortError") showManualCopy();
        }
      });
    }
  }

  const csrf = () =>
    document.querySelector('meta[name="csrf-token"]')?.content ||
    document.querySelector('input[name="csrf_token"]')?.value ||
    "";

  const proposeBtn = document.getElementById("propose-habits");
  if (proposeBtn) {
    proposeBtn.addEventListener("click", async () => {
      const note = document.getElementById("agent-note")?.value?.trim() || "";
      const status = document.getElementById("agent-status");
      const box = document.getElementById("agent-proposals");
      if (!status || !box) return;
      status.textContent = "Proposing…";
      proposeBtn.disabled = true;
      box.innerHTML = "";
      try {
        const res = await fetch("/api/onboarding/propose", {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            Accept: "application/json",
            "X-CSRFToken": csrf(),
          },
          body: JSON.stringify({ note, csrf_token: csrf() }),
        });
        const data = await res.json();
        if (!res.ok) {
          status.textContent = data.error || "Could not propose habits.";
          return;
        }
        status.textContent = `${data.message} Source: ${data.source}.`;
        if (!data.proposals?.length) {
          box.innerHTML = "<p class='hint'>No clear habits detected. Fill the fields manually.</p>";
          return;
        }
        data.proposals.forEach((p) => {
          const row = document.createElement("div");
          row.className = "proposal";
          row.innerHTML = `
            <strong>${p.title}</strong>
            <span class="hint">Suggested: ${p.value}</span>
            <button type="button" class="btn btn-small btn-ghost" data-apply="${p.field}" data-value="${p.value}">Apply to form</button>
          `;
          box.appendChild(row);
        });
      } catch (_err) {
        status.textContent = "Could not reach the local agent.";
      } finally {
        proposeBtn.disabled = false;
      }
    });

    document.getElementById("agent-proposals")?.addEventListener("click", (ev) => {
      const btn = ev.target.closest("[data-apply]");
      if (!btn) return;
      const field = btn.getAttribute("data-apply");
      const value = btn.getAttribute("data-value");
      const select = document.querySelector(`[data-habit-field="${field}"]`);
      if (select) {
        select.value = value;
        btn.textContent = "Applied — review before saving";
      }
    });
  }

  document.querySelectorAll(".like-form, .pass-form").forEach((form) => {
    form.addEventListener("submit", async (ev) => {
      if (!window.fetch) return;
      ev.preventDefault();
      const fd = new FormData(form);
      if (!fd.get("csrf_token")) fd.set("csrf_token", csrf());
      const btn = form.querySelector("button[type=submit]");
      if (btn) btn.disabled = true;
      try {
        const res = await fetch(form.action, {
          method: "POST",
          headers: {
            Accept: "application/json",
            "X-Requested-With": "XMLHttpRequest",
            "X-CSRFToken": csrf(),
          },
          body: fd,
        });
        const data = await res.json();
        if (!res.ok) {
          alert(data.error || "Request failed.");
          if (btn) btn.disabled = false;
          return;
        }
        if (form.classList.contains("pass-form")) {
          const card = form.closest(".profile-card");
          if (card) {
            card.style.opacity = "0.4";
            card.style.transition = "opacity 0.25s ease";
            setTimeout(() => card.remove(), 250);
          }
          return;
        }
        const row = form.closest(".like-row");
        if (row) {
          row.innerHTML = `<span class="liked-badge">${data.mutual ? "Match — chat unlocked" : "You liked this"}</span>`;
        }
        if (data.mutual) {
          const hero = form.closest(".profile-card")?.querySelector(".profile-hero");
          if (hero && !hero.querySelector(".btn-clay")) {
            const link = document.createElement("p");
            link.style.margin = "0.6rem 0 0";
            const uid = fd.get("liked_id");
            link.innerHTML = `<a class="btn btn-small btn-clay" href="/chat/${uid}">Open private chat</a>`;
            hero.appendChild(link);
          }
        }
      } catch (_err) {
        form.submit();
      }
    });
  });
})();
