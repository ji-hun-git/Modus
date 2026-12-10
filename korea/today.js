function todayWorkspace(ui) {
  const {el,group,button,book,commit,openTopic,say} = ui;
  const core = HistoryCore;
  const names = {act:"확인할 변화",ask:"원문 대조 필요",defer:"확인 보류",silent:"추가 알림 없음"};
  let decisions = new Map();
  let queue = Promise.resolve();
  const allowed = new Set();
  const failed = new Set();
  function modelCheck(flags,t,event) {
    const d = el("details","","model-check"), msg = el("p","","muted");
    msg.setAttribute("role","status");
    const key = JSON.stringify([t.id,event?.key,flags]);
    const work = el("div","");
    async function request() {
      const res = await Device.request("/review-proposal",{method:"POST",headers:{"Content-Type":"application/json"},
        credentials:"omit",referrerPolicy:"no-referrer",body:JSON.stringify(flags)});
      if (!res.ok) throw Error();
      return res.json();
    }
    async function check(automatic = false) {
      run.disabled = true; msg.textContent = "이 기기의 Deep Agents가 변경 상태를 확인하고 있습니다.";
      const cache = decisions;
      try {
        if (!automatic && failed.delete(key)) cache.delete(key);
        if (!cache.has(key)) {
          const pending = queue.then(() => {
            if (cache !== decisions || !d.isConnected || (automatic && !allowed.has(t.id))) throw Error();
            return request();
          });
          queue = pending.catch(() => {});
          cache.set(key,pending);
        }
        const r = await cache.get(key);
        const verified = r.verified === true && r.proposal === Review.policy(flags);
        msg.textContent = verified ?
          "Deep Agents가 제안하고 규칙으로 확인한 결과는 ‘" + names[r.proposal] + "’입니다. 사용 모델 " + r.model :
          "모델의 제안을 검증하지 못했습니다. 화면에는 로컬 규칙의 판단을 표시합니다.";
        work.replaceChildren();
        if (verified && event && ["act","ask"].includes(r.proposal)) {
          const draft = event.question?.text || (r.proposal === "ask" ? "서로 다른 정정본 중 어느 원문을 다음 상담의 근거로 삼으면 될까요?" :
            "「" + event.before.title + "」의 이전 내용과 달라진 부분을 이번 상담에서 확인하고 싶습니다.");
          work.append(el("p",draft,"quote"),button(event.question ? "이 질문에 비교 자료 연결" : "이 질문과 근거 보관",
            () => accept(t,event,{draft,model:r.model,action:r.proposal}),"primary"));
        }
        if (!verified && cache === decisions) failed.add(key);
      } catch { if (cache === decisions) failed.add(key); msg.textContent = "이 실행 환경에서 모델 응답을 받지 못했습니다. 로컬 규칙으로 계속 볼 수 있습니다."; }
      finally { run.disabled = false; }
    }
    const run = button("로컬 모델로 판단 확인",() => check(false));
    d.append(el("summary","판단 과정 보기"),el("p","기본 판단은 이 탭의 규칙으로 실행합니다. 선택하면 변경 종류와 연결·종료·알림·확인 여부만 이 기기의 모델에 보냅니다.","muted"),run,msg,work);
    if (event && t.localReview && allowed.has(t.id) && ["act","ask"].includes(Review.policy(flags))) { d.open = true; check(true); }
    return d;
  }
  function accept(t,e,proposal = null) {
    commit(b => {
      const dest = b.topics.find(x => x.id === t.id);
      if (!dest || (dest.reviewLog || []).some(x => x.key === e.key)) return;
      const add = e.after.map(a => a.id);
      if (e.change === "public") {
        const old = e.before;
        let latest = b.assets.find(a => a.revises === old.id && a.labelLookup?.fingerprint === e.fingerprint);
        if (!latest) {
          latest = {...old,id:core.id(),created:core.now(),day:e.retrieved.slice(0,10),quote:e.text,revises:old.id,
            labelLookup:{...old.labelLookup,retrieved:e.retrieved,fingerprint:e.fingerprint}};
          b.assets.push(latest);
        }
        add.push(latest.id);
      }
      dest.links = [...new Set([...dest.links,...add])];
      dest.dismissed = dest.dismissed.filter(id => !add.includes(id));
      if (proposal && !e.question) core.addQuestion(dest,proposal.draft);
      const note = e.question ? "질문 「"+e.question.text.slice(0,160)+"」의 비교 자료를 확인함" :
        proposal ? proposal.model + "의 " + proposal.action + " 제안을 확인하고 상담 질문과 근거를 보관함" :
        e.change === "conflict" ? "상충하는 정정본을 모두 연결함" : "이전 원문과 새 근거를 함께 연결함";
      (dest.reviewLog ||= []).push({key:e.key,at:core.now(),note});
    });
    openTopic(t.id); say("비교한 원문을 고민에 연결했습니다. 상담 준비 메모에서 함께 볼 수 있습니다.");
  }
  function changeSheet(t,e) {
    const flags = Review.flags(t,e), action = Review.policy(flags);
    const article = el("article","","change-sheet");
    article.append(el("p",t.question,"case-caption"),el("h2",e.change === "public" ? "저장한 설명서 문구가 바뀌었습니다" :
      e.change === "unknown" ? "설명서 판본을 확인할 수 없습니다" : e.change === "conflict" ? "같은 자료에 정정본이 두 개 이상 있습니다" : "연결한 기록에 정정본이 왔습니다"));
    const compare = group("compare-lines");
    if (e.question) article.append(el("strong",e.question.text),el("p",e.reason));
    function passage(label,a) {
      const anchor = e.question?.passage;
      const match = anchor && (a === e.before ? anchor : core.correspondingPassage(e.before,a,anchor));
      const panel = group("passage",el("small",label),el("strong",a.title),el("p",match || a.quote,"record-quote"),
        el("small",(a.day || "날짜 미상") + "　" + a.issuer + (a.locator ? "　" + a.locator : "")));
      if (match && match !== a.quote) {
        const all = el("details"); all.append(el("summary","보관한 발췌 전체"),el("p",a.quote,"record-quote"));
        // A qualification outside the cited line can be the reason for this alert.
        if (a !== e.before && match === anchor) all.open = true;
        panel.append(all);
      }
      compare.append(panel);
    }
    passage("기존에 연결한 원문",e.before);
    for (const a of e.after) passage("정정본",a);
    if (e.change === "public") passage("다시 조회한 공개 근거",{...e.before,day:e.retrieved.slice(0,10),quote:e.text});
    article.append(compare);
    if (e.question) {
      const packet = QuestionReview.packet(book(),e.question);
      if (packet) {
        const box = el("details"), result = el("p","","form-note");
        result.setAttribute("role","status");
        const run = button("발췌를 로컬 HARI 모델로 대조",async () => {
          run.disabled = true; result.textContent = "이 기기에서 원문을 대조하고 있습니다.";
          try {
            const response = await Device.request("/question-comparison",{method:"POST",headers:{"Content-Type":"application/json"},
              credentials:"omit",referrerPolicy:"no-referrer",body:JSON.stringify(packet)});
            if (response.status === 429) { result.textContent = "다른 원문을 대조하고 있습니다. 잠시 후 다시 눌러 주세요."; return; }
            if (!response.ok) throw Error();
            const r = await response.json(), cited = packet.excerpts[r.citation-1];
            const labels = {keep:"기존 답 유지",review:"다시 확인",uncertain:"판단 보류"};
            result.textContent = "모델 제안 · "+labels[r.decision]+(cited ? "　선택한 원문 · "+cited.text : "　선택한 원문 없음")+
              "　질문의 답변 근거는 직접 확인한 뒤 바꿀 수 있습니다.";
          } catch { result.textContent = "로컬 모델을 사용할 수 없습니다. 위의 두 판본을 직접 대조할 수 있습니다."; }
          finally { run.disabled = false; }
        });
        box.append(el("summary","이 질문의 원문 대조"),el("p","실행하면 이 질문, 연결한 한 행, 비교할 발췌 최대 네 행과 판본 번호를 같은 기기의 모델에 보냅니다.","muted"),run,result);
        article.append(box);
      }
    }
    if (e.change !== "unknown") article.append(group("actions",button("이 비교를 고민에 연결",() => accept(t,e),"primary")));
    else article.append(el("p","오프라인 보관본이거나, 저장 당시의 비교 정보가 부족합니다. 고민에서 공식 원문을 다시 열 수 있습니다.","muted"),
      button("연결한 고민 열기",() => openTopic(t.id)));
    article.append(modelCheck(flags,t,e)); return article;
  }
  function page() {
    const b = book(), root = group("today-layout"), lane = group("today-stream");
    const desk = group("today-index",el("h2","이어 볼 고민"));
    for (const t of b.topics) {
      desk.append(button(t.question,() => openTopic(t.id),"case-link"),
        el("small",t.state === "closed" ? "마무리함" : t.delivery === "quiet" ? "알림 쉬는 중" : "추적 중"));
    }
    if (!b.topics.length) desk.append(el("p","고민을 적으면 이곳에서 이어 볼 수 있습니다.","muted"));
    root.append(lane,desk);
    function draw(publicByTopic = new Map(), pending = false) {
      lane.replaceChildren();
      const quiet = [], panels = [];
      for (const t of b.topics) {
        const events = [...Review.revisions(b,t),...(publicByTopic.get(t.id) || [])];
        for (const e of events) {
          const f = Review.flags(t,e), decision = Review.policy(f);
          if (decision === "silent") quiet.push([t,f]);
          else panels.push(changeSheet(t,e));
        }
        if (!events.length) quiet.push([t,Review.flags(t,null)]);
      }
      if (panels.length) lane.append(...panels);
      else lane.append(group("quiet-page",el("h2",pending ? "공개 설명서를 대조하고 있습니다" : "지금 다시 볼 변경 사항이 없습니다"),
        el("p","연결해 둔 원문에 정정이 생기거나 저장한 설명서 문구가 바뀌면 여기서 함께 볼 수 있습니다.","muted")));
      if (quiet.length && !pending) {
        const details = el("details","","quiet-log"); details.append(el("summary","알림을 만들지 않은 이유"));
        for (const [t,f] of quiet) details.append(el("strong",t.question),el("p",f.closed ? "마무리한 고민입니다." :
          f.quiet ? "이 고민의 알림을 쉬기로 했습니다." : f.seen ? "이미 확인한 변화입니다." : "연결한 자료에서 새로운 변화가 확인되지 않았습니다.","muted"),modelCheck(f,t));
        lane.append(details);
      }
    }
    const hasPublic = b.topics.some(t => b.assets.some(a => a.labelLookup && t.links.includes(a.id)));
    draw(new Map(),hasPublic);
    if (hasPublic) (async () => {
      let catalog = {products:[],sync:"unavailable"};
      try {
        const res = await fetch("labels.json",{credentials:"omit",cache:"no-store"});
        if (res.ok) catalog = Medicine.catalog(await res.json());
      } catch { /* missing live source stays unresolved */ }
      const map = new Map();
      for (const t of b.topics) map.set(t.id,await Review.publicEvents(b,t,catalog,Medicine));
      if (root.isConnected) draw(map);
    })();
    return root;
  }
  return {page,allows:id => allowed.has(id), consent(id,on) { if (on) allowed.add(id); else allowed.delete(id); },
    reset() { decisions = new Map(); allowed.clear(); failed.clear(); }};
}
