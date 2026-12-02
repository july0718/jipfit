import React, { useCallback, useEffect, useState } from "react";
import { groupPyeongLabel, horizonLabel } from "./display.mjs";
import { PreferenceEditor, emptyPreferences } from "./Experience";

const guest = {username: null, email: null, favorites: []};

async function accountRequest(action, body) {
  const response = await fetch("/api/account" + action, {
    method: body ? "POST" : "GET", credentials: "same-origin", cache: "no-store",
    headers: body ? {"Content-Type": "application/json", "X-Jipfit-Action": "1"} : {},
    body: body ? JSON.stringify(body) : undefined
  });
  const result = await response.json().catch(() => ({}));
  if (!response.ok) {
    const fallback = response.status >= 500 ? "서버에 잠시 연결할 수 없습니다. 잠시 후 다시 시도해 주세요." : "입력 형식을 확인해 주세요.";
    const error = new Error(typeof result.detail === "string" ? result.detail : fallback);
    error.status = response.status;
    throw error;
  }
  return result;
}

export function useAccount() {
  const [profile, setProfile] = useState(guest);
  const [message, setMessage] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(true);
  const [onboarding, setOnboarding] = useState(false);

  useEffect(() => {
    let active = true;
    accountRequest("").then(data => { if (active) setProfile(data); })
      .catch(() => { if (active) setMessage("계정 정보를 불러올 수 없습니다."); })
      .finally(() => { if (active) setBusy(false); });
    return () => { active = false; };
  }, []);

  useEffect(() => {
    if (!profile.username || busy) return;
    let active = true;
    let pending = false;
    async function refresh() {
      if (pending || document.hidden) return;
      pending = true;
      try {
        const next = await accountRequest("");
        if (active) setProfile(next);
      } catch { /* Keep the last profile until the next refresh. */ }
      finally { pending = false; }
    }
    const timer = setInterval(refresh, 60000);
    window.addEventListener("focus", refresh);
    return () => { active = false; clearInterval(timer); window.removeEventListener("focus", refresh); };
  }, [profile.username, busy]);

  const submit = useCallback(async (action, body) => {
    setBusy(true);
    setMessage("");
    setNotice("");
    try {
      setProfile(await accountRequest(action, body));
      return true;
    } catch (err) {
      if (action !== "/login" && err.status === 401) setProfile(guest);
      setMessage(err.message);
      return false;
    } finally {
      setBusy(false);
    }
  }, []);

  return {profile, setProfile, busy, setBusy, message, setMessage, notice, setNotice, submit, onboarding, setOnboarding};
}

export function NoteEditor({ initial, busy, save, label }) {
  return <form className="note-editor" onSubmit={e => {
    e.preventDefault();
    save(new FormData(e.currentTarget).get("note"));
  }}><label>{label}<textarea name="note" defaultValue={initial} maxLength={2000} rows={3}/></label>
    <button disabled={busy}>메모 저장</button></form>;
}

function Account({account, home, homes, resolveHome, onSelect, compared, horizon, onOpenComparison, onAddCompared, districts, onApplyPreferences}) {
  const {profile, setProfile, busy, setBusy, message, setMessage, notice, setNotice, submit: submitAccount} = account;
  const [mode, setMode] = useState("");
  const [preferencesOpen, setPreferencesOpen] = useState(false);
  useEffect(() => {
    if (profile.username && profile.preferences === undefined && account.onboarding) {
      setPreferencesOpen(false); account.setOnboarding(false); setNotice("가입을 완료했어요. 관심 단지를 저장해보세요.");
    }
  }, [profile.username, profile.preferences, account.onboarding]);

  const [loginUsername, setLoginUsername] = useState("");
  const [loginPw, setLoginPw] = useState("");

  const [regUsername, setRegUsername] = useState("");
  const [usernameChecked, setUsernameChecked] = useState(null);
  const [regEmail, setRegEmail] = useState("");
  const [codeSent, setCodeSent] = useState(false);
  const [regCode, setRegCode] = useState("");
  const [regPw, setRegPw] = useState("");
  const [regPwConfirm, setRegPwConfirm] = useState("");

  const [findTab, setFindTab] = useState("id");
  const [findEmail, setFindEmail] = useState("");
  const [foundUsername, setFoundUsername] = useState("");
  const [resetUsername, setResetUsername] = useState("");
  const [resetEmail, setResetEmail] = useState("");
  const [resetCodeSent, setResetCodeSent] = useState(false);
  const [resetCode, setResetCode] = useState("");
  const [resetPw, setResetPw] = useState("");
  const [resetPwConfirm, setResetPwConfirm] = useState("");

  const [pwOpen, setPwOpen] = useState(false);
  const [currentPw, setCurrentPw] = useState("");
  const [newPw, setNewPw] = useState("");
  const [newPwConfirm, setNewPwConfirm] = useState("");

  function resetTempStates() {
    setMessage("");
    setNotice("");
    setLoginPw("");
    setRegUsername("");
    setUsernameChecked(null);
    setRegEmail("");
    setCodeSent(false);
    setRegCode("");
    setRegPw("");
    setRegPwConfirm("");
    setFindTab("id");
    setFindEmail("");
    setFoundUsername("");
    setResetUsername("");
    setResetEmail("");
    setResetCodeSent(false);
    setResetCode("");
    setResetPw("");
    setResetPwConfirm("");
    setCurrentPw("");
    setNewPw("");
    setNewPwConfirm("");
  }

  function switchMode(nextMode) {
    const target = mode === nextMode ? "" : nextMode;
    resetTempStates();
    if (target !== "login") setLoginUsername("");
    setMode(target);
  }

  async function submit(action, body) {
    if (await submitAccount(action, body)) {
      if (action === "/logout") {setPreferencesOpen(false); account.setOnboarding(false);}
      setMode("");
      resetTempStates();
      setLoginUsername("");
      setPwOpen(false);
    }
  }

  async function handleLogin(event) {
    event.preventDefault();
    await submit("/login", {username: loginUsername, password: loginPw});
  }

  async function handleCheckUsername() {
    setBusy(true);
    setMessage("");
    setNotice("");
    try {
      const res = await accountRequest("/check-username", {username: regUsername});
      setUsernameChecked({ok: !!res.available, text: res.message});
    } catch (err) {
      setUsernameChecked({ok: false, text: err.message});
    } finally {
      setBusy(false);
    }
  }

  async function handleSendRegisterCode() {
    setBusy(true);
    setMessage("");
    setNotice("");
    try {
      const res = await accountRequest("/send-register-code", {email: regEmail});
      setCodeSent(true);
      setNotice(res.message);
    } catch (err) {
      setMessage(err.message);
    } finally {
      setBusy(false);
    }
  }

  async function handleRegister(event) {
    event.preventDefault();
    if (regPw !== regPwConfirm) {
      setMessage("비밀번호가 일치하지 않습니다.");
      return;
    }
    const ok = await submitAccount("/register", {
      username: regUsername,
      email: regEmail,
      code: regCode,
      password: regPw,
    });
    if (ok) {setMode(""); resetTempStates(); setPreferencesOpen(true); account.setOnboarding(true);}
  }

  async function handleFindUsername(event) {
    event.preventDefault();
    setBusy(true);
    setMessage("");
    setNotice("");
    setFoundUsername("");
    try {
      const res = await accountRequest("/find-username", {email: findEmail});
      setFoundUsername(res.username);
    } catch (err) {
      setMessage(err.message);
    } finally {
      setBusy(false);
    }
  }

  async function handleSendResetCode() {
    setBusy(true);
    setMessage("");
    setNotice("");
    try {
      const res = await accountRequest("/send-reset-code", {username: resetUsername, email: resetEmail});
      setResetCodeSent(true);
      setNotice(res.message);
    } catch (err) {
      setMessage(err.message);
    } finally {
      setBusy(false);
    }
  }

  async function handleResetPassword(event) {
    event.preventDefault();
    if (resetPw !== resetPwConfirm) {
      setMessage("새 비밀번호가 일치하지 않습니다.");
      return;
    }
    setBusy(true);
    setMessage("");
    setNotice("");
    try {
      const res = await accountRequest("/reset-password", {
        username: resetUsername,
        email: resetEmail,
        code: resetCode,
        new_password: resetPw,
      });
      const targetUser = resetUsername;
      resetTempStates();
      setLoginUsername(targetUser);
      setMode("login");
      setNotice(res.message);
    } catch (err) {
      setMessage(err.message);
    } finally {
      setBusy(false);
    }
  }

  async function handleChangePassword(event) {
    event.preventDefault();
    if (newPw !== newPwConfirm) {
      setMessage("새 비밀번호가 일치하지 않습니다.");
      return;
    }
    setBusy(true);
    setMessage("");
    setNotice("");
    try {
      const next = await accountRequest("/change-password", {
        current_password: currentPw,
        new_password: newPw,
      });
      setProfile(next);
      setPwOpen(false);
      setCurrentPw("");
      setNewPw("");
      setNewPwConfirm("");
      setNotice("비밀번호가 변경되었습니다.");
    } catch (err) {
      if (err.status === 401) setProfile(guest);
      setMessage(err.message);
    } finally {
      setBusy(false);
    }
  }

  const saved = home && profile.favorites.some(f => f.complex_id === home.complex_id && f.area_group === home.area_group);
  const lookup = (id, area) => homes?.find(g => g.complex_id === id && (area == null || g.area_group === area));
  const areaLabel = (id, area) => {
    const row = lookup(id, area);
    return row ? groupPyeongLabel(row) : area + "㎡군";
  };
  async function openSaved(keys, action) {
    setBusy(true);
    setMessage("");
    try {
      const items = await Promise.all(keys.map(([id, area]) => lookup(id, area) || resolveHome(id, area)));
      action(items);
    } catch (error) {
      setMessage(error.message);
    } finally {
      setBusy(false);
    }
  }
  const notes = profile.notes || [];
  const note = notes.find(n => n.complex_id === home?.complex_id)?.note || "";
  const notifications = profile.favorites.filter(f => f.new_trades > 0 || f.new_month);

  const regPwMatched = regPwConfirm.length > 0 && regPw === regPwConfirm;
  const resetPwMatched = resetPwConfirm.length > 0 && resetPw === resetPwConfirm;
  const changePwMatched = newPwConfirm.length > 0 && newPw === newPwConfirm;

  return <section className="account panel" aria-label="내 관심 단지">
    <div className="account-row">
      <h2>{profile.username ? "내 집핏" : "로그인 · 회원가입"}</h2>
      {profile.username ? <>
        <div className="account-identity"><strong>{profile.username}님</strong>{profile.email && <small>{profile.email}</small>}</div>
        <div className="account-session-buttons"><button type="button" disabled={busy} aria-pressed={pwOpen} onClick={() => {
          setPwOpen(!pwOpen);
          setCurrentPw("");
          setNewPw("");
          setNewPwConfirm("");
          setMessage("");
          setNotice("");
        }}>비밀번호 변경</button>
        <button type="button" disabled={busy} onClick={() => submit("/logout", {})}>로그아웃</button></div>
      </> : [
        ["login", "로그인"],
        ["register", "회원가입"],
        ["find", "계정 찾기"],
      ].map(([key, label]) => <button key={key} type="button" disabled={busy} aria-pressed={mode === key}
        onClick={() => switchMode(key)}>{label}</button>)}
    </div>

    {!profile.username && !mode && <p>검색·비교·가격 전망은 비회원도 이용할 수 있어요. 로그인하면 관심 단지와 비교 목록을 저장하고 다음에도 이어서 볼 수 있어요.</p>}

    {!profile.username && mode === "login" && <form key="login" onSubmit={handleLogin}>
      <label>아이디
        <input name="username" required minLength={3} maxLength={32} pattern="[A-Za-z0-9_]+"
          autoComplete="username" placeholder="영문·숫자·밑줄 3~32자"
          value={loginUsername} onChange={e => setLoginUsername(e.target.value)}/>
      </label>
      <label>비밀번호
        <input name="password" required type="password" minLength={10} maxLength={128}
          autoComplete="current-password" placeholder="10자 이상"
          value={loginPw} onChange={e => setLoginPw(e.target.value)}/>
      </label>
      <button disabled={busy}>로그인하기</button>
    </form>}

    {!profile.username && mode === "register" && <form key="register" onSubmit={handleRegister}>
      <label>아이디
        <div className="account-inline-field">
          <input name="username" required minLength={3} maxLength={32} pattern="[A-Za-z0-9_]+"
            autoComplete="username" placeholder="영문·숫자·밑줄 3~32자"
            value={regUsername} onChange={e => { setRegUsername(e.target.value); setUsernameChecked(null); }}/>
          <button type="button" disabled={busy || !regUsername} onClick={handleCheckUsername}>중복확인</button>
        </div>
      </label>
      {usernameChecked && <p className={`account-hint ${usernameChecked.ok ? "ok" : "err"}`}>{usernameChecked.text}</p>}

      <label>이메일
        <div className="account-inline-field">
          <input name="email" type="email" required minLength={5} maxLength={254}
            autoComplete="email" placeholder="example@domain.com"
            value={regEmail} onChange={e => { setRegEmail(e.target.value); setCodeSent(false); }}/>
          <button type="button" disabled={busy || !regEmail} onClick={handleSendRegisterCode}>
            {codeSent ? "재발송" : "인증번호 받기"}
          </button>
        </div>
      </label>

      <label>인증번호 (6자리)
        <input name="code" required pattern="\d{6}" maxLength={6} inputMode="numeric"
          autoComplete="one-time-code" placeholder="이메일로 받은 6자리 숫자"
          value={regCode} onChange={e => setRegCode(e.target.value)}/>
      </label>

      <label>비밀번호
        <input name="password" required type="password" minLength={10} maxLength={128}
          autoComplete="new-password" placeholder="10자 이상"
          value={regPw} onChange={e => setRegPw(e.target.value)}/>
      </label>
      <label>비밀번호 확인
        <input name="password_confirm" required type="password" minLength={10} maxLength={128}
          autoComplete="new-password" placeholder="비밀번호를 다시 입력"
          value={regPwConfirm} onChange={e => setRegPwConfirm(e.target.value)}/>
      </label>
      {regPwConfirm.length > 0 && <p className={`account-hint ${regPwMatched ? "ok" : "err"}`}>
        {regPwMatched ? "비밀번호가 일치합니다." : "비밀번호가 일치하지 않습니다."}
      </p>}

      <p>가입 후 선호 조건을 선택적으로 설정할 수 있어요. 입력을 건너뛰어도 괜찮아요.</p>
      <button disabled={busy || (regPwConfirm.length > 0 && !regPwMatched)}>가입 후 선호 정보 선택</button>
    </form>}

    {!profile.username && mode === "find" && <div className="account-find">
      <div className="account-subtabs" role="tablist">
        <button type="button" role="tab" aria-selected={findTab === "id"}
          className={findTab === "id" ? "active" : ""}
          onClick={() => { setFindTab("id"); setMessage(""); setNotice(""); }}>아이디 찾기</button>
        <button type="button" role="tab" aria-selected={findTab === "pw"}
          className={findTab === "pw" ? "active" : ""}
          onClick={() => { setFindTab("pw"); setMessage(""); setNotice(""); }}>비밀번호 재설정</button>
      </div>

      {findTab === "id" ? <>
        <form key="find-id" onSubmit={handleFindUsername}>
          <label>가입한 이메일
            <input name="email" type="email" required minLength={5} maxLength={254}
              autoComplete="email" placeholder="example@domain.com"
              value={findEmail} onChange={e => { setFindEmail(e.target.value); setFoundUsername(""); }}/>
          </label>
          <button disabled={busy}>아이디 찾기</button>
        </form>
        {foundUsername && <div className="account-result-box">
          <p>회원님의 아이디는 <strong>{foundUsername}</strong> 입니다.</p>
          <div className="account-inline-field">
            <button type="button" disabled={busy} onClick={() => {
              const target = foundUsername;
              resetTempStates();
              setLoginUsername(target);
              setMode("login");
            }}>이 아이디로 로그인</button>
            <button type="button" disabled={busy} onClick={() => {
              const target = foundUsername;
              const email = findEmail;
              setResetUsername(target);
              setResetEmail(email);
              setFindTab("pw");
              setMessage("");
              setNotice("");
            }}>비밀번호 재설정</button>
          </div>
        </div>}
      </> : <form key="find-pw" onSubmit={handleResetPassword}>
        <label>아이디
          <input name="username" required minLength={3} maxLength={32} pattern="[A-Za-z0-9_]+"
            autoComplete="username" placeholder="영문·숫자·밑줄 3~32자"
            value={resetUsername} onChange={e => { setResetUsername(e.target.value); setResetCodeSent(false); }}/>
        </label>
        <label>이메일
          <div className="account-inline-field">
            <input name="email" type="email" required minLength={5} maxLength={254}
              autoComplete="email" placeholder="example@domain.com"
              value={resetEmail} onChange={e => { setResetEmail(e.target.value); setResetCodeSent(false); }}/>
            <button type="button" disabled={busy || !resetUsername || !resetEmail} onClick={handleSendResetCode}>
              {resetCodeSent ? "재발송" : "인증번호 받기"}
            </button>
          </div>
        </label>
        <label>인증번호 (6자리)
          <input name="code" required pattern="\d{6}" maxLength={6} inputMode="numeric"
            autoComplete="one-time-code" placeholder="이메일로 받은 6자리 숫자"
            value={resetCode} onChange={e => setResetCode(e.target.value)}/>
        </label>
        <label>새 비밀번호
          <input name="new_password" required type="password" minLength={10} maxLength={128}
            autoComplete="new-password" placeholder="10자 이상"
            value={resetPw} onChange={e => setResetPw(e.target.value)}/>
        </label>
        <label>새 비밀번호 확인
          <input name="new_password_confirm" required type="password" minLength={10} maxLength={128}
            autoComplete="new-password" placeholder="새 비밀번호를 다시 입력"
            value={resetPwConfirm} onChange={e => setResetPwConfirm(e.target.value)}/>
        </label>
        {resetPwConfirm.length > 0 && <p className={`account-hint ${resetPwMatched ? "ok" : "err"}`}>
          {resetPwMatched ? "비밀번호가 일치합니다." : "비밀번호가 일치하지 않습니다."}
        </p>}
        <button disabled={busy || (resetPwConfirm.length > 0 && !resetPwMatched)}>비밀번호 재설정</button>
      </form>}
    </div>}

    {profile.username && pwOpen && <form key="change-pw" onSubmit={handleChangePassword}>
      <label>현재 비밀번호
        <input name="current_password" required type="password" minLength={10} maxLength={128}
          autoComplete="current-password" placeholder="현재 비밀번호"
          value={currentPw} onChange={e => setCurrentPw(e.target.value)}/>
      </label>
      <label>새 비밀번호
        <input name="new_password" required type="password" minLength={10} maxLength={128}
          autoComplete="new-password" placeholder="10자 이상"
          value={newPw} onChange={e => setNewPw(e.target.value)}/>
      </label>
      <label>새 비밀번호 확인
        <input name="new_password_confirm" required type="password" minLength={10} maxLength={128}
          autoComplete="new-password" placeholder="새 비밀번호를 다시 입력"
          value={newPwConfirm} onChange={e => setNewPwConfirm(e.target.value)}/>
      </label>
      {newPwConfirm.length > 0 && <p className={`account-hint ${changePwMatched ? "ok" : "err"}`}>
        {changePwMatched ? "비밀번호가 일치합니다." : "비밀번호가 일치하지 않습니다."}
      </p>}
      <button disabled={busy || (newPwConfirm.length > 0 && !changePwMatched)}>비밀번호 변경 저장</button>
    </form>}

    {profile.username && <>
      {profile.preferences !== undefined && <section className="member-preferences" aria-label="내 선호 조건">
        {preferencesOpen ? <PreferenceEditor key={profile.username} initial={profile.preferences} districts={districts}
          busy={busy} onSkip={() => {setPreferencesOpen(false); account.setOnboarding(false);}}
          onSave={async value => {if (await submitAccount("/preferences", value)) {
            setPreferencesOpen(false); account.setOnboarding(false); setNotice("선호 정보를 저장했어요.");
          }}}/> : <>
            <h3>내 선호 조건</h3>
            <p>{Object.values(profile.preferences || {}).some(v => v != null && v !== "")
              ? [profile.preferences.district || "서울 전체", profile.preferences.purpose,
                  profile.preferences.price_min != null && `${profile.preferences.price_min}억 이상`,
                  profile.preferences.price_max != null && `${profile.preferences.price_max}억 이하`,
                  ({small: "60㎡ 이하", medium: "60~85㎡", large: "85㎡ 초과"})[profile.preferences.size]].filter(Boolean).join(" · ")
              : "아직 설정하지 않았어요. 필요할 때 추가할 수 있어요."}</p>
            <div className="account-preference-actions"><button type="button" disabled={busy} onClick={() => setPreferencesOpen(true)}>수정하기</button>
              <button type="button" disabled={busy} onClick={() => onApplyPreferences({...emptyPreferences, ...profile.preferences})}>내 조건으로 집 찾기</button>
              <button type="button" disabled={busy || !Object.keys(profile.preferences || {}).length}
                onClick={() => submitAccount("/preferences", emptyPreferences)}>선호 정보 지우기</button></div>
          </>}
      </section>}
      <section className="account-section" aria-labelledby="saved-homes-title">
        <div className="account-section-heading"><h3 id="saved-homes-title">관심 단지</h3><span>{profile.favorites.length}개</span></div>
        {home && <button className="account-wide-action" disabled={busy} onClick={() => submit("/favorite", {
          complex_id: home.complex_id, area_group: home.area_group, save: !saved
        })}>{home.name} {groupPyeongLabel(home)} {saved ? "관심 해제" : "관심 등록"}</button>}
        {profile.favorites.length === 0 ? <p className="account-empty">마음에 드는 단지를 관심 목록에 담아보세요.</p>
          : <ul className="account-card-list">{profile.favorites.map(f => <li className="account-item-card" key={JSON.stringify([f.complex_id, f.area_group])}>
            <strong>{f.name}</strong><small>{areaLabel(f.complex_id, f.area_group)} · {f.address}</small>
            <div className="account-card-actions">
              <button disabled={busy} onClick={() => openSaved([[f.complex_id, f.area_group]], ([item]) => onSelect(item))}>단지 보기</button>
              <button disabled={busy || (compared.length >= 4 && !compared.some(c => c.complex_id === f.complex_id))}
                onClick={() => openSaved([[f.complex_id, f.area_group]], ([item]) => {
                  const included = compared.some(c => c.complex_id === item.complex_id);
                  const next = included ? compared.map(c => c.complex_id === item.complex_id ? item : c) : [...compared, item];
                  // One home is not a comparison yet: put it in the tray and keep the comparison window closed.
                  if (next.length < 2) {
                    if (!compared.some(c => c.complex_id === item.complex_id && c.area_group === item.area_group)) onAddCompared(item);
                    return;
                  }
                  onOpenComparison(next, horizon);
                })}>비교 담기</button>
              <button className="account-secondary-action" disabled={busy} onClick={() => submit("/favorite", {complex_id: f.complex_id, area_group: f.area_group, save: false})}>관심 해제</button>
            </div></li>)}</ul>}
      </section>
      <section className="account-section" aria-labelledby="saved-comparisons-title">
        <div className="account-section-heading"><h3 id="saved-comparisons-title">저장한 비교</h3><span>{(profile.comparison_lists?.length || 0) + (profile.comparisons?.length || 0)}개</span></div>
        {compared.length === 2 ? <button className="account-wide-action" disabled={busy} onClick={() => submit("/comparison", {
          left_id: compared[0].complex_id, left_area: compared[0].area_group,
          right_id: compared[1].complex_id, right_area: compared[1].area_group, months: horizon
        })}>현재 2개 후보 저장 · {horizonLabel(horizon)}</button>
          : compared.length > 2 && !profile.comparison_lists ? <p className="account-section-note">저장은 2개 단지까지, 화면 비교는 최대 4개까지 가능해요.</p> : null}
        {!profile.comparisons?.length && !profile.comparison_lists?.length && <p className="account-empty">비교 화면에서 목록을 저장하면 여기에 모여요.</p>}
        <div className="account-card-list">
          {(profile.comparison_lists || []).map(list => <div className="account-item-card saved-comparison" key={list.id}>
            <strong>{list.name}</strong><small>{list.items.length}개 단지 · {horizonLabel(list.months)} 전망</small>
            <div className="account-card-actions"><button type="button" disabled={busy} onClick={() => openSaved(list.items.map(item => [item.complex_id, item.area_group]),
              items => onOpenComparison(items, list.months))}>다시 비교하기</button>
              <button type="button" className="account-secondary-action" disabled={busy} onClick={() => submitAccount("/comparison-list/delete", {id: list.id})}>비교 삭제</button></div>
          </div>)}
          {(profile.comparisons || []).map(c => {
            const left = lookup(c.left_id, c.left_area), right = lookup(c.right_id, c.right_area);
            return <div className="account-item-card saved-comparison" key={JSON.stringify([profile.username, c.left_id, c.left_area, c.right_id, c.right_area, c.months])}>
              <div className="saved-home-pair"><p><strong>{left?.name || c.left_id}</strong><small>{areaLabel(c.left_id, c.left_area)}</small></p>
                <p><strong>{right?.name || c.right_id}</strong><small>{areaLabel(c.right_id, c.right_area)}</small></p></div>
              <span className="account-horizon-tag">{horizonLabel(c.months)} 전망</span>
              <div className="account-card-actions"><button disabled={busy} onClick={() => openSaved([[c.left_id, c.left_area], [c.right_id, c.right_area]], items => onOpenComparison(items, c.months))}>다시 비교하기</button>
                <button className="account-secondary-action" disabled={busy} onClick={() => submit("/comparison", {...c, save: false})}>비교 삭제</button></div>
              <details className="account-memo-details"><summary>비교 메모 {c.note ? "수정" : "추가"}</summary>
                <NoteEditor key={c.note} label="비교 메모" initial={c.note} busy={busy}
                  save={text => submit("/comparison", {...c, note: text})}/></details>
            </div>;
          })}
        </div>
      </section>
      <section className="account-section" aria-labelledby="saved-notes-title">
        <div className="account-section-heading"><h3 id="saved-notes-title">단지 메모</h3><span>{notes.length}개</span></div>
        {home && <NoteEditor key={JSON.stringify([profile.username, home.complex_id, note])} initial={note} busy={busy}
          label={home.name + " 메모"} save={text => submit("/note", {complex_id: home.complex_id, note: text})}/>}
        {!home && notes.length === 0 && <p className="account-empty">단지 상세에서 남긴 메모를 여기서 확인할 수 있어요.</p>}
        <div className="account-card-list">{notes.map(n => <div className="account-item-card" key={n.complex_id}>
          <strong>{lookup(n.complex_id)?.name || n.complex_id}</strong><p className="account-note-text">{n.note}</p>
          <div className="account-card-actions"><button disabled={busy} onClick={() => openSaved([[n.complex_id]], ([item]) => onSelect(item))}>단지 보기</button></div>
        </div>)}</div>
      </section>
      <section className="account-section" aria-labelledby="saved-alerts-title">
        <div className="account-section-heading"><h3 id="saved-alerts-title">관심 단지 알림</h3><span>{notifications.length}개</span></div>
        {notifications.length === 0 && <p className="account-empty">새로운 거래나 전망이 생기면 알려드려요.</p>}
        <div className="account-card-list">{notifications.map(f => <div className="account-item-card" key={JSON.stringify([f.complex_id, f.area_group])}>
          <strong>{f.name}</strong><small>{areaLabel(f.complex_id, f.area_group)}</small>
          <p className="account-note-text">{[f.new_trades > 0 && "새 거래 " + f.new_trades + "건", f.new_month && "새 전망 기준월 " + f.new_month].filter(Boolean).join(" · ")}</p>
          <div className="account-card-actions"><button disabled={busy} onClick={() => submit("/seen", {complex_id: f.complex_id, area_group: f.area_group,
            latest_trade_id: f.latest_trade_id, new_month: f.new_month})}>읽음으로 표시</button></div></div>)}</div>
      </section>
    </>}
    {notice && <p className="account-hint ok" role="status">{notice}</p>}
    {message && <p role="alert">{message}</p>}
  </section>;
}

export default React.memo(Account);
