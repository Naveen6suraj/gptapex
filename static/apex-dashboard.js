(() => {
  const $ = (id) => document.getElementById(id);
  let selectedId = null;
  let selectedModel = null;
  let missions = [];
  let toastTimer;
  const api = async (path, options = {}) => {
    const response = await fetch(`/api/apex${path}`, {
      credentials: 'same-origin',
      headers: {'Content-Type': 'application/json', ...(options.headers || {})},
      ...options,
    });
    const body = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(body.detail || body.message || `Request failed (${response.status})`);
    return body;
  };
  const notify = (message, error = false) => {
    const el = $('toast'); el.textContent = message; el.classList.toggle('error', error); el.classList.add('show');
    clearTimeout(toastTimer); toastTimer = setTimeout(() => el.classList.remove('show'), 3800);
  };
  const show = (value, note = 'Updated just now') => { $('result').textContent = JSON.stringify(value, null, 2); $('result-note').textContent = note; };
  const missionActionIds = ['make-plan', 'compile-workflow', 'inspect', 'review', 'ai-review', 'recommend-tests', 'cancel-mission', 'build-project-index', 'inspect-preview', 'run-specialist', 'generate-fix'];
  const setBusy = (busy) => missionActionIds.forEach((id) => { const el = $(id); if (el && selectedId) el.disabled = busy; });
  const enableActions = (enabled) => missionActionIds.forEach((id) => { const el = $(id); if (el) el.disabled = !enabled; });
  const renderMissions = () => {
    const host = $('missions'); host.replaceChildren();
    if (!missions.length) { const p = document.createElement('p'); p.className = 'muted'; p.textContent = 'No missions yet. Create one to begin.'; host.append(p); return; }
    missions.forEach((mission) => {
      const button = document.createElement('button'); button.type = 'button'; button.className = `mission-item${mission.id === selectedId ? ' selected' : ''}`;
      const title = document.createElement('strong'); title.textContent = mission.title;
      const meta = document.createElement('span'); meta.className = 'mission-meta';
      const state = document.createElement('span'); state.textContent = mission.state;
      const id = document.createElement('span'); id.textContent = mission.id;
      meta.append(state, id); button.append(title, meta); button.addEventListener('click', () => selectMission(mission.id)); host.append(button);
    });
  };
  const renderModelInventory = (inv) => {
    const host = $('model-inventory');
    if (!host) return;
    host.replaceChildren();
    if (!inv || !inv.ollama_online) {
      host.append(make('p', 'operator-empty', inv?.reason || 'Local Ollama is offline. Start Ollama on http://127.0.0.1:11434 to manage models.'));
      return;
    }
    const selName = inv.currently_selected?.name || selectedModel || null;
    if (selName) selectedModel = selName;
    const selCard = make('article', 'operator-card');
    selCard.append(make('h4', '', 'Currently Selected'));
    selCard.append(make('p', '', selName ? `${selName} (${inv.currently_selected?.installed ? 'Installed & Ready' : 'Not installed'})` : 'Auto-select best installed model'));
    host.append(selCard);

    const instCard = make('article', 'operator-card');
    instCard.append(make('h4', '', `Installed & Ready (${(inv.installed_ready || []).length})`));
    if (!(inv.installed_ready || []).length) {
      instCard.append(make('p', 'muted', 'No local Ollama models installed.'));
    } else {
      inv.installed_ready.forEach((m) => {
        const caps = [
          m.size_gb ? `${m.size_gb} GB` : null,
          m.quantization || null,
          m.tools_verified === true ? 'tools verified' : (m.tools_verified === false ? 'no native tools' : null),
          m.vision_verified === true ? 'vision verified' : null,
          m.context_length ? `ctx ${m.context_length}` : null,
          m.hardware_fit || null,
        ].filter(Boolean).join(' · ');
        const row = make('div', 'operator-actions');
        row.append(make('span', '', `${m.name} (${caps})`));
        const pick = make('button', m.name === selectedModel ? 'primary' : 'secondary', m.name === selectedModel ? 'Selected' : 'Select');
        pick.type = 'button';
        pick.addEventListener('click', async () => {
          pick.disabled = true;
          try {
            await api('/models/select', {method: 'POST', body: JSON.stringify({model: m.name, scope: 'global'})});
            selectedModel = m.name;
            notify(`Selected model: ${m.name}`);
            await loadModelInventory();
          } catch (err) { notify(err.message, true); pick.disabled = false; }
        });
        row.append(pick);
        instCard.append(row);
      });
    }
    host.append(instCard);

    const recCard = make('article', 'operator-card');
    recCard.append(make('h4', '', 'Recommended for This Hardware'));
    const hw = inv.hardware_profile || {};
    recCard.append(make('p', 'muted', `${hw.cpu || 'CPU'} · ${hw.ram_gb || 16} GB RAM · ${hw.gpu || 'GPU'} (${hw.vram_gb || 4} GB VRAM)`));
    (inv.recommended_for_hardware || []).forEach((r) => {
      recCard.append(make('p', '', `${r.name} · ${r.installed ? 'Installed & Ready' : 'Not Installed'} · ${r.hardware_fit} · ${r.recommended_for}`));
    });
    host.append(recCard);

    const notInstCard = make('article', 'operator-card');
    notInstCard.append(make('h4', '', `Not Installed (${(inv.not_installed || []).length})`));
    if (!(inv.not_installed || []).length) {
      notInstCard.append(make('p', 'muted', 'All hardware-recommended models are installed.'));
    } else {
      inv.not_installed.forEach((r) => {
        const row = make('div', 'operator-actions');
        row.append(make('span', '', `${r.name} · ~${r.approx_download_gb} GB download · ${r.hardware_fit}`));
        const installBtn = make('button', 'secondary', 'Install');
        installBtn.type = 'button';
        installBtn.addEventListener('click', async () => {
          if (!window.confirm(`Download and install local Ollama model "${r.name}"?\n\nApproximate download size: ~${r.approx_download_gb} GB\nHardware fit: ${r.hardware_fit}`)) return;
          installBtn.disabled = true;
          try {
            const started = await api('/models/pull', {method: 'POST', body: JSON.stringify({model: r.name, confirmed: true})});
            notify(`Started installing ${r.name}`);
            const pollId = started.pull?.pull_id;
            const poll = async () => {
              if (!pollId) return;
              const st = await api(`/models/pull/${encodeURIComponent(pollId)}`);
              await loadModelInventory();
              if (st.pull && ['downloading', 'queued'].includes(st.pull.status)) {
                setTimeout(poll, 1500);
              } else if (st.pull?.verified_installed) {
                notify(`${r.name} installed and verified`);
              } else if (st.pull?.error) {
                notify(st.pull.error, true);
              }
            };
            setTimeout(poll, 1000);
          } catch (err) { notify(err.message, true); installBtn.disabled = false; }
        });
        row.append(installBtn);
        notInstCard.append(row);
      });
    }
    host.append(notInstCard);

    const pulls = inv.installation_progress || [];
    if (pulls.length) {
      const progCard = make('article', 'operator-card');
      progCard.append(make('h4', '', 'Installation Progress'));
      pulls.forEach((p) => {
        progCard.append(make('p', '', `${p.model} · ${p.status} · ${p.percent || 0}% · ${p.detail || ''}${p.error ? ' · ' + p.error : ''}`));
      });
      host.append(progCard);
    }
  };
  const loadModelInventory = async () => {
    try { renderModelInventory(await api('/models/inventory')); }
    catch (err) { const host = $('model-inventory'); if (host) host.textContent = err.message; }
  };
  const loadMissions = async () => { const data = await api('/missions?limit=100'); missions = data.missions || []; renderMissions(); if (selectedId && missions.some(m => m.id === selectedId)) await selectMission(selectedId, false); };
  const make = (tag, className, text) => {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = String(text);
    return node;
  };
  const renderProjectIntelligence = (projectIndex, preview) => {
    const host = $('project-intelligence'); host.replaceChildren();
    if (!projectIndex && !preview) {
      host.append(make('p', 'operator-empty', 'No project index or local preview inspected for this mission yet.'));
      return;
    }
    if (projectIndex) {
      const card = make('article', 'operator-card');
      const langs = Object.entries(projectIndex.languages || {}).map(([k, v]) => `${k} (${v})`).join(', ') || 'none detected';
      const manifests = (projectIndex.manifests || []).join(', ') || 'none';
      card.append(make('h4', '', `Project index · ${projectIndex.file_count || 0} files`));
      card.append(make('p', '', `Languages: ${langs}`));
      card.append(make('p', 'muted', `Manifests: ${manifests}`));
      host.append(card);
    }
    if (preview) {
      const card = make('article', 'operator-card');
      card.append(make('h4', '', `Local preview · ${preview.ok ? 'OK' : 'Error'} (${preview.status ?? 'n/a'})`));
      card.append(make('p', '', `URL: ${preview.url || ''} · Title: ${preview.title || '(none)'}`));
      if (preview.error) card.append(make('p', 'muted', preview.error));
      host.append(card);
    }
  };
  const renderOperatorControls = (approvals, proposals, recommendations = []) => {
    const host = $('operator-controls'); host.replaceChildren();
    let visible = 0;
    (recommendations || []).forEach((rec) => {
      if (!Array.isArray(rec.argv) || !rec.argv.length) return;
      visible += 1;
      const card = make('article', 'operator-card');
      card.append(make('h4', '', `Recommended test · ${rec.id}`));
      card.append(make('p', '', `Command: ${rec.argv.join(' ')} · ${rec.reason || ''}`));
      const actions = make('div', 'operator-actions');
      const prep = make('button', 'secondary', 'Prepare test for approval');
      prep.addEventListener('click', async () => {
        prep.disabled = true;
        try {
          const result = await api(`/missions/${selectedId}/verification/prepare`, {method:'POST', body:JSON.stringify({recommendation_id: rec.id})});
          show(result, 'Test command prepared for approval'); notify('Approval request created'); await selectMission(selectedId);
        } catch (error) { notify(error.message, true); prep.disabled = false; }
      });
      actions.append(prep); card.append(actions); host.append(card);
    });
    (approvals || []).forEach((approval) => {
      visible += 1;
      const card = make('article', 'operator-card');
      card.append(make('h4', '', `Command approval · ${approval.status}`));
      card.append(make('p', '', `Exact command: ${(approval.argv || []).join(' ')} · Expires: ${approval.expires_at || 'not available'}`));
      if (approval.result) card.append(make('pre', '', JSON.stringify(approval.result, null, 2)));
      if (approval.status === 'pending') {
        const actions = make('div', 'operator-actions');
        const approve = make('button', 'primary', 'Approve & execute this exact command');
        approve.addEventListener('click', async () => {
          if (!window.confirm(`Run this exact command in the mission workspace?\n\n${(approval.argv || []).join(' ')}`)) return;
          approve.disabled = true;
          try {
            const result = await api(`/approvals/${encodeURIComponent(approval.id)}/approve`, {method:'POST'});
            show(result, 'Approved command execution result'); notify('Approved command finished'); await selectMission(selectedId);
          } catch (error) { notify(error.message, true); approve.disabled = false; }
        });
        actions.append(approve); card.append(actions);
      }
      host.append(card);
    });
    (proposals || []).forEach((proposal) => {
      visible += 1;
      const card = make('article', 'operator-card');
      card.append(make('h4', '', `Change proposal · ${proposal.status}`));
      card.append(make('p', '', `File: ${proposal.path} · SHA-256 checked before apply`));
      card.append(make('pre', '', proposal.diff || 'No diff available'));
      if (proposal.status === 'pending' || proposal.status === 'applied') {
        const actions = make('div', 'operator-actions');
        if (proposal.status === 'pending') {
          const apply = make('button', 'primary', 'Approve & apply change');
          apply.addEventListener('click', async () => {
            if (!window.confirm(`Apply the reviewed change to ${proposal.path}?`)) return;
            apply.disabled = true;
            try { const result = await api(`/missions/${selectedId}/changes/${encodeURIComponent(proposal.id)}/approve`, {method:'POST'}); show(result, 'Approved change application'); notify('Change applied with backup retained'); await selectMission(selectedId); }
            catch (error) { notify(error.message, true); apply.disabled = false; }
          });
          actions.append(apply);
        } else {
          const rollback = make('button', 'secondary danger', 'Rollback to verified backup');
          rollback.addEventListener('click', async () => {
            if (!window.confirm(`Restore the verified backup for ${proposal.path}?`)) return;
            rollback.disabled = true;
            try { const result = await api(`/missions/${selectedId}/changes/${encodeURIComponent(proposal.id)}/rollback`, {method:'POST'}); show(result, 'Rollback result'); notify('Verified backup restored'); await selectMission(selectedId); }
            catch (error) { notify(error.message, true); rollback.disabled = false; }
          });
          actions.append(rollback);
        }
        card.append(actions);
      }
      host.append(card);
    });
    if (!visible) host.append(make('p', 'operator-empty', 'No approvals or change proposals for this mission yet.'));
  };
  const renderWorkflowTasks = (tasks) => {
    const host = $('workflow-tasks'); host.replaceChildren();
    if (!tasks || !tasks.length) { host.append(make('p', 'operator-empty', 'No compiled workflow tasks yet. Generate a plan, then compile it.')); return; }
    tasks.forEach((task) => {
      const card = make('article', 'operator-card');
      card.append(make('h4', '', `${task.parameters?.title || task.step_key} · ${task.status}`));
      card.append(make('p', '', task.parameters?.description || ''));
      if (task.parameters?.requires_approval) {
        card.append(make('p', 'muted', 'This task is marked as requiring approval. Read-only inspection cannot satisfy that approval.'));
      } else if (task.status === 'queued') {
        const actions = make('div', 'operator-actions');
        const inspect = make('button', 'secondary', 'Run explicitly selected read-only file listing');
        inspect.addEventListener('click', async () => {
          if (!window.confirm(`Run a read-only file listing for workflow task ${task.parameters?.id}?`)) return;
          const path = window.prompt('Workspace-relative directory (use . for project root):', '.');
          if (path === null) return;
          inspect.disabled = true;
          try {
            const result = await api(`/missions/${selectedId}/workflow/execute-inspection`, {method:'POST', body:JSON.stringify({task_id: task.parameters.id, action:'list_files', path})});
            show(result, 'Read-only workflow task evidence'); notify('Inspection task completed'); await selectMission(selectedId);
          } catch (error) { notify(error.message, true); inspect.disabled = false; }
        });
        actions.append(inspect); card.append(actions);
      }
      if (task.result) card.append(make('pre', '', JSON.stringify(task.result, null, 2)));
      host.append(card);
    });
  };
  const renderAgentReports = (reports) => {
    const host = $('agent-reports'); host.replaceChildren();
    if (!reports || !reports.length) { host.append(make('p', 'operator-empty', 'No specialist reports yet. Run an agent to request a local-model analysis.')); return; }
    [...reports].reverse().forEach((report) => {
      const card = make('article', 'operator-card');
      card.append(make('h4', '', `${report.agent_name} · ${report.confidence} confidence`));
      card.append(make('p', '', report.summary));
      if (report.findings?.length) card.append(make('pre', '', JSON.stringify(report.findings, null, 2)));
      if (report.recommendations?.length) card.append(make('p', '', `Recommendations: ${report.recommendations.join(' · ')}`));
      card.append(make('p', 'muted', `Model: ${report.model} · Advisory only · No tools or execution`));
      host.append(card);
    });
  };
  const selectMission = async (id, refreshList = true) => {
    selectedId = id; const data = await api(`/missions/${encodeURIComponent(id)}`); const m = data.mission;
    $('detail-title').textContent = m.title; $('detail-request').textContent = m.request; $('mission-state').textContent = m.state;
    enableActions(true);
    const isTerminal = ['completed', 'partially_completed', 'failed', 'cancelled'].includes(m.state);
    $('cancel-mission').disabled = isTerminal;
    if (refreshList) renderMissions();
    const [steps, approvals, changes, workflow, agentReports, projectIndex] = await Promise.all([
      api(`/missions/${id}/steps`).catch(() => ({steps: []})),
      api(`/missions/${id}/approvals`).catch(() => ({approvals: []})),
      api(`/missions/${id}/changes`).catch(() => ({proposals: []})),
      api(`/missions/${id}/workflow`).catch(() => ({tasks: []})),
      api(`/missions/${id}/agents/reports`).catch(() => ({reports: []})),
      api(`/missions/${id}/project-index`).catch(() => ({index: null})),
    ]);
    const recs = (m.metadata && m.metadata.verification_recommendations && m.metadata.verification_recommendations.recommendations) || [];
    renderProjectIntelligence(projectIndex.index || (m.metadata && m.metadata.project_index), m.metadata && m.metadata.latest_local_preview);
    renderOperatorControls(approvals.approvals, changes.proposals, recs);
    renderWorkflowTasks(workflow.tasks);
    renderAgentReports(agentReports.reports);
    show({mission: m, steps: steps.steps, approvals: approvals.approvals, change_proposals: changes.proposals}, 'Mission record and persisted evidence');
  };
  const runAction = async (label, action) => {
    if (!selectedId) return;
    setBusy(true);
    try { const result = await action(); show(result, label); notify(`${label} completed`); await loadMissions(); }
    catch (error) { notify(error.message, true); show({error: error.message}, 'Action failed'); }
    finally { setBusy(false); }
  };
  $('create-form').addEventListener('submit', async (event) => {
    event.preventDefault();
    try {
      const created = await api('/missions', {method: 'POST', body: JSON.stringify({title: $('mission-title').value.trim(), request: $('mission-request').value.trim(), workspace: $('workspace').value.trim()})});
      $('create-form').reset(); await loadMissions(); await selectMission(created.mission.id); notify('Mission created. No project commands were run.');
    } catch (error) { notify(error.message, true); }
  });
  $('refresh').addEventListener('click', () => loadMissions().catch(e => notify(e.message, true)));
  if ($('refresh-models')) $('refresh-models').addEventListener('click', () => loadModelInventory());
  $('check-diagnostics').addEventListener('click', async () => {
    try { const diag = await api('/runtime/diagnostics'); show(diag, 'Runtime & Ollama diagnostics'); notify(diag.ollama?.available ? 'Ollama connected' : 'Ollama unavailable'); }
    catch (error) { notify(error.message, true); }
  });
  $('cancel-mission').addEventListener('click', () => {
    if (!selectedId || !window.confirm('Cancel this mission?')) return;
    runAction('Cancel mission', () => api(`/missions/${selectedId}/transition`, {method:'POST', body:JSON.stringify({state:'cancelled', reason:'Cancelled by operator'})}));
  });
  $('make-plan').addEventListener('click', () => runAction('Local AI plan', () => api(`/missions/${selectedId}/plan`, {method:'POST', body:JSON.stringify(selectedModel ? {model: selectedModel} : {})})));
  $('compile-workflow').addEventListener('click', () => runAction('Compiled workflow', () => api(`/missions/${selectedId}/compile-plan`, {method:'POST'})));
  $('inspect').addEventListener('click', () => runAction('Read-only project inspection', () => api(`/missions/${selectedId}/inspect`, {method:'POST', body:JSON.stringify({actions:[{id:'dashboard_inventory',action:'list_files',path:'.'}]})})));
  $('review').addEventListener('click', () => runAction('Evidence review', () => api(`/missions/${selectedId}/review`, {method:'POST'})));
  $('ai-review').addEventListener('click', () => runAction('Local AI review', () => api(`/missions/${selectedId}/ai-review`, {method:'POST', body:JSON.stringify(selectedModel ? {model: selectedModel} : {})})));
  $('recommend-tests').addEventListener('click', () => runAction('Test recommendations', () => api(`/missions/${selectedId}/verification/recommendations`, {method:'POST'})));
  $('build-project-index').addEventListener('click', () => runAction('Project metadata index', () => api(`/missions/${selectedId}/project-index`, {method:'POST'})));
  $('inspect-preview').addEventListener('click', () => {
    const url = $('preview-url').value.trim();
    if (!url) { notify('Enter a local preview URL, such as http://127.0.0.1:3000.', true); return; }
    runAction('Local preview inspection', () => api(`/missions/${selectedId}/preview/inspect`, {method:'POST', body:JSON.stringify({url})}));
  });
  $('run-specialist').addEventListener('click', () => {
    const agent_id = $('specialist-agent').value;
    runAction(`${agent_id} specialist report`, () => api(`/missions/${selectedId}/agents/run`, {method:'POST', body:JSON.stringify(selectedModel ? {agent_id, model: selectedModel} : {agent_id})}));
  });
  $('generate-fix').addEventListener('click', () => {
    const path = $('fix-path').value.trim();
    const error_evidence = $('fix-error').value.trim();
    if (!path || !error_evidence) { notify('Enter a project-relative source path and actual error evidence.', true); return; }
    runAction('Local AI fix proposal', () => api(`/missions/${selectedId}/changes/generate`, {method:'POST', body:JSON.stringify(selectedModel ? {path, error_evidence, model: selectedModel} : {path, error_evidence})}));
  });
  const health = async () => {
    try { const h = await api('/health'); $('health-dot').classList.add('ok'); $('health-text').textContent = h.ok ? 'APEX API connected' : 'APEX unavailable'; }
    catch (e) { $('health-dot').classList.add('bad'); $('health-text').textContent = 'APEX API unavailable'; notify(e.message, true); }
  };
  enableActions(false); health(); loadMissions().catch(e => notify(e.message, true)); loadModelInventory();
})();
