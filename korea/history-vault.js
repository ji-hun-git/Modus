const HistoryVault = (() => {
  "use strict";
  const enc = new TextEncoder();
  const dec = new TextDecoder();
  const limit = 48 * 1024 * 1024;
  function base64(bytes) {
    const chunks = [];
    for (let i = 0; i < bytes.length; i += 0x6000) chunks.push(String.fromCharCode(...bytes.subarray(i, i + 0x6000)));
    return btoa(chunks.join(""));
  }
  const bytes = s => Uint8Array.from(atob(s), c => c.charCodeAt(0));
  async function key(password, salt) {
    const material = await crypto.subtle.importKey("raw", enc.encode(password), "PBKDF2", false, ["deriveKey"]);
    return crypto.subtle.deriveKey({name:"PBKDF2", salt, iterations:600000, hash:"SHA-256"}, material,
      {name:"AES-GCM", length:256}, false, ["encrypt","decrypt"]);
  }
  async function seal(book, password) {
    const raw = enc.encode(JSON.stringify(HistoryCore.validate(book)));
    if (raw.length > limit * .74) throw new Error("보관 파일 용량을 초과했습니다.");
    const salt = crypto.getRandomValues(new Uint8Array(16)), iv = crypto.getRandomValues(new Uint8Array(12));
    const data = await crypto.subtle.encrypt({name:"AES-GCM", iv}, await key(password, salt), raw);
    return JSON.stringify({format:"modus-private-v1", salt:base64(salt), iv:base64(iv), data:base64(new Uint8Array(data))});
  }
  async function unseal(text, password) {
    if (text.length > limit) throw new Error("보관 파일 용량을 초과했습니다.");
    try {
      const obj = JSON.parse(text);
      if (obj.format !== "modus-private-v1" || typeof obj.data !== "string") throw Error();
      const salt = bytes(obj.salt), iv = bytes(obj.iv);
      if (salt.length !== 16 || iv.length !== 12) throw Error();
      const raw = await crypto.subtle.decrypt({name:"AES-GCM", iv}, await key(password, salt), bytes(obj.data));
      return HistoryCore.validate(JSON.parse(dec.decode(raw)));
    } catch {
      throw new Error("열 수 없습니다. 보관 파일과 암호를 확인해 주세요.");
    }
  }
  async function checksum(raw) {
    return Array.from(new Uint8Array(await crypto.subtle.digest("SHA-256",raw)), b => b.toString(16).padStart(2,"0")).join("");
  }
  async function attachment(file) {
    if (!file || !file.size) throw new Error("빈 파일입니다.");
    if (file.size > 8 * 1024 * 1024) throw new Error("원본 한 개는 최대 8 MB까지 첨부할 수 있습니다.");
    if (!/\.(pdf|txt|csv|png|jpe?g)$/i.test(file.name)) throw new Error("PDF, TXT, CSV, PNG, JPG 원본을 선택해 주세요.");
    const raw = new Uint8Array(await file.arrayBuffer());
    const hash = await checksum(raw);
    return {name:file.name, data:base64(raw), hash};
  }
  function download(blob, name) {
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url; link.download = name; link.click();
    setTimeout(() => URL.revokeObjectURL(url), 30000);
  }
  return {seal, unseal, attachment, bytes, checksum, download};
})();
