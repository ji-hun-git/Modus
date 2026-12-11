const Device = (() => {
  let token="", password="", revision=0, profile="", session=0;  // session counts token changes; it is not the token
  async function request(path,options) {
    if (!/^\/(?:device\/(?:create|unlock|save|previous|lock)|personal-evidence|medical-excerpt|report-row-reader|report-ocr|agent\/chat|review-proposal|question-comparison|agent\/state|agent\/approve)$/.test(path)) throw Error("지원하지 않는 로컬 요청입니다.");
    return fetch(path,{...options,redirect:"error",cache:"no-store",
      headers:{...options.headers,...(token?{Authorization:"Bearer "+token}:{})}});
  }
  async function post(action,body) {
    const r=await request("/device/"+action,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body)});
    if (!r.ok) throw Error(({401:"공간 이름과 암호를 확인하거나 공간을 다시 여세요.",409:action==="create"?"이미 사용 중인 공간 이름입니다.":"다른 창에서 저장했습니다. 이 창의 변경을 백업한 뒤 다시 여세요.",
      404:"복원할 이전 저장본이 없습니다."})[r.status] || "기기에 저장하거나 읽을 수 없습니다. 연결과 저장 공간을 확인하세요.");
    return r.json();
  }
  async function open(name,pw,create,restorePrevious=false) {
    const enc=new TextEncoder(), material=await crypto.subtle.importKey("raw",enc.encode(pw),"PBKDF2",false,["deriveBits"]);
    const bits=await crypto.subtle.deriveBits({name:"PBKDF2",salt:enc.encode("modus-device-access-v1/"+name),iterations:600000,hash:"SHA-256"},material,256);
    const proof=Array.from(new Uint8Array(bits),b=>b.toString(16).padStart(2,"0")).join("");
    const body={name,proof}; if(create) body.blob=await HistoryVault.seal(HistoryCore.empty(),pw);
    const result=await post(create?"create":"unlock",body);
    token=result.token;session++;
    try {
      const source=restorePrevious?await post("previous",{}):result;
      if(source.revision!==result.revision) throw Error("저장본이 바뀌었습니다. 공간을 다시 여세요.");
      const restored=await HistoryVault.unseal(source.blob,pw);
      profile=name;password=pw;revision=result.revision;
      if(restorePrevious)await save(restored);
      return restored;
    } catch(e) {await lock();throw e;}
  }
  async function save(book) {
    if (!profile) throw Error("공간이 잠겨 있습니다.");
    const blob=await HistoryVault.seal(book,password);
    const result=await post("save",{blob,revision}); revision=result.revision;
  }
  async function previous() {
    const r=await post("previous",{});
    if(r.revision!==revision) throw Error("다른 창의 변경을 먼저 확인하세요.");
    return HistoryVault.unseal(r.blob,password);
  }
  async function lock() {
    try {if(token) await post("lock",{});}
    finally {token="";password="";revision=0;profile="";session++;}
  }
  return {open,save,previous,lock,request,get profile(){return profile;},get session(){return session;}};
})();
