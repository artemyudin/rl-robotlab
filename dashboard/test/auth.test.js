const test = require('node:test');
const assert = require('node:assert');
const crypto = require('crypto');
const auth = require('../build/auth');

const SECRET = 'test-session-secret';

function cfg(over) {
  return Object.assign({
    enabled: true,
    secret: SECRET,
    issuer: 'https://idp.example',
    clientId: 'lab-client',
    clientSecret: 'client-secret',
    redirectUri: 'http://localhost/api/v1/auth/callback',
    serviceToken: 'svc-token',
    godEmails: ['god@example.com'],
    cookieSecure: false,
  }, over || {});
}

function cookie(token) {
  return { cookie: 'lab_session=' + encodeURIComponent(token) };
}

test('auth stays off unless AUTH_ENABLED is set', () => {
  const c = auth.loadAuthConfig({});
  assert.equal(c.enabled, false);
  assert.equal(auth.authorize('POST', '/api/v1/queue', {}, c).status, 200);
});

test('signed session round-trips and a bad mac is rejected', () => {
  const token = auth.signToken({ role: 'user', sub: 'u1', email: 'a@b.c', csrf: 'abc', exp: Date.now() + 1000 }, SECRET);
  const payload = auth.verifyToken(token, SECRET);
  assert.equal(payload.role, 'user');
  assert.equal(auth.verifyToken(token.slice(0, -2) + 'xx', SECRET), null);
  assert.equal(auth.verifyToken(token, SECRET, Date.now() + 5000), null);
});

test('role claims: god email and admin, otherwise user', () => {
  const emails = ['god@example.com'];
  assert.equal(auth.roleFromClaims({ email: 'God@example.com' }, emails), 'god');
  assert.equal(auth.roleFromClaims({ role: 'admin' }, emails), 'god');
  assert.equal(auth.roleFromClaims({ roles: ['user', 'god'] }, emails), 'god');
  assert.equal(auth.roleFromClaims({ email: 'a@b.c', role: 'user' }, emails), 'user');
});

test('MFA accepts amr, acr, or a firebase second factor', () => {
  assert.equal(auth.mfaSatisfied({ amr: ['pwd', 'otp'] }), true);
  assert.equal(auth.mfaSatisfied({ acr: 'urn:mace:incommon:iap:silver' }), false);
  assert.equal(auth.mfaSatisfied({ acr: 'http://schemas.openid.net/pape/policies/2007/06/multi-factor' }), true);
  assert.equal(auth.mfaSatisfied({ firebase: { sign_in_second_factor: 'totp' } }), true);
  assert.equal(auth.mfaSatisfied({ amr: ['pwd'] }), false);
});

test('a human write without a session is 401, and a bad csrf is 403', () => {
  const c = cfg();
  assert.equal(auth.authorize('POST', '/api/v1/runs', {}, c).status, 401);
  const lab = { role: 'user', sub: 'u1', email: 'a@b.c', csrf: 'csrf-1', exp: Date.now() + 1000 };
  const headers = cookie(auth.signToken(lab, SECRET));
  assert.equal(auth.authorize('POST', '/api/v1/runs', headers, c).status, 403);
  headers['x-csrf-token'] = 'csrf-1';
  const ok = auth.authorize('POST', '/api/v1/runs', headers, c);
  assert.equal(ok.status, 200);
  assert.equal(ok.lab.role, 'user');
});

test('queue pause is god-only; a service bearer is god; trainer callbacks stay open', () => {
  const c = cfg();
  const user = cookie(auth.signToken({ role: 'user', sub: 'u', email: 'a@b.c', csrf: 'c', exp: Date.now() + 1000 }, SECRET));
  user['x-csrf-token'] = 'c';
  assert.equal(auth.authorize('POST', '/api/v1/queue', user, c).error, 'god role required');
  const god = cookie(auth.signToken({ role: 'god', sub: 'g', email: 'god@example.com', csrf: 'c', exp: Date.now() + 1000 }, SECRET));
  god['x-csrf-token'] = 'c';
  assert.equal(auth.authorize('POST', '/set_queue_state', god, c).status, 200);
  const svc = auth.authorize('POST', '/api/v1/queue', { authorization: 'Bearer svc-token' }, c);
  assert.equal(svc.lab.role, 'god');
  assert.equal(auth.authorize('POST', '/update_job_status', {}, c).status, 200);
});

test('a public session read still attaches a valid cookie', () => {
  const c = cfg();
  const headers = cookie(auth.signToken({ role: 'user', sub: 'u', email: 'a@b.c', csrf: 'c', exp: Date.now() + 1000 }, SECRET));
  const d = auth.authorize('GET', '/api/v1/session', headers, c);
  assert.equal(d.status, 200);
  assert.equal(d.lab.email, 'a@b.c');
});

test('id_token must be RS256, match nonce, and carry MFA', () => {
  const { publicKey, privateKey } = crypto.generateKeyPairSync('rsa', { modulusLength: 2048 });
  const jwk = publicKey.export({ format: 'jwk' });
  jwk.kid = 'k1';
  jwk.alg = 'RS256';
  jwk.use = 'sig';
  const now = Date.now();
  function jwt(claims) {
    const header = Buffer.from(JSON.stringify({ alg: 'RS256', kid: 'k1' })).toString('base64url');
    const body = Buffer.from(JSON.stringify(claims)).toString('base64url');
    const sig = crypto.createSign('RSA-SHA256').update(header + '.' + body).sign(privateKey).toString('base64url');
    return header + '.' + body + '.' + sig;
  }
  const c = cfg();
  const good = {
    iss: c.issuer,
    aud: c.clientId,
    exp: Math.floor(now / 1000) + 60,
    nonce: 'n1',
    email: 'god@example.com',
    sub: 's1',
    amr: ['mfa'],
  };
  const claims = auth.verifyIdToken(jwt(good), { keys: [jwk] }, c, 'n1', now);
  assert.equal(claims.email, 'god@example.com');
  assert.throws(() => auth.verifyIdToken(jwt(Object.assign({}, good, { amr: ['pwd'] })), { keys: [jwk] }, c, 'n1', now), /MFA/);
  assert.throws(() => auth.verifyIdToken(jwt(good), { keys: [jwk] }, c, 'other', now), /nonce/);
});

test('local sign-in is the page until an issuer is configured', () => {
  const local = cfg({ issuer: '', clientId: '', clientSecret: '', redirectUri: '', devPassword: 'pw', devMfaCode: '' });
  assert.equal(auth.oidcConfigured(local), false);
  assert.equal(auth.oidcConfigured(cfg()), true);
  assert.equal(auth.authorize('POST', '/api/v1/auth/login', {}, local).status, 200);
  assert.throws(() => auth.devLoginIdentity({ email: 'a@b.c', password: 'no', code: '1', role: 'god' }, local), /password/);
  assert.throws(() => auth.devLoginIdentity({ email: 'a@b.c', password: 'pw', code: '', role: 'god' }, local), /second factor/);
  const god = auth.devLoginIdentity({ email: 'A@b.c', password: 'pw', code: '123456', role: 'god' }, local);
  assert.equal(god.role, 'god');
  const user = auth.devLoginIdentity({ email: 'a@b.c', password: 'pw', code: 'x', role: 'user' }, local);
  assert.equal(user.role, 'user');
  assert.match(auth.devLoginPage('password rejected'), /password rejected/);
  assert.match(auth.devLoginPage(''), /Second factor/);
});

test('GitHub sign-in requires the account multi-factor flag', () => {
  const c = cfg({
    githubClientId: 'Iv1.abcdefghij',
    githubClientSecret: '0123456789abcdef0123456789abcdef01234567',
    godGithub: ['frenb'],
    godEmails: [],
    publicUrl: '',
    githubRedirectUri: '',
  });
  assert.equal(auth.githubConfigured(c), true);
  assert.equal(auth.githubConfigured(cfg()), false);
  assert.match(auth.githubCredentialError(c.githubClientId, c.githubClientId), /not the client secret/);
  assert.equal(auth.githubConfigured(Object.assign({}, c, { githubClientSecret: c.githubClientId })), false);
  assert.throws(() => auth.githubIdentity({ login: 'frenb', id: 1, two_factor_authentication: false }, [], c), /multi-factor/);
  assert.throws(() => auth.githubIdentity({ login: 'frenb', id: 1 }, [], c), /multi-factor/);
  const god = auth.githubIdentity({ login: 'Frenb', id: 5, email: null, two_factor_authentication: true }, [{ email: 'a@b.c', primary: true, verified: true }], c);
  assert.equal(god.role, 'god');
  assert.equal(god.email, 'a@b.c');
  const user = auth.githubIdentity({ login: 'other', id: 9, email: 'o@b.c', two_factor_authentication: true }, [], c);
  assert.equal(user.role, 'user');
  const url = auth.githubAuthorizeUrl(c, 'http://localhost/api/v1/auth/callback', 'state');
  assert.ok(url.indexOf('client_id=Iv1.abcdefghij') >= 0);
  assert.ok(url.indexOf('read%3Auser') >= 0);
  assert.deepEqual(auth.githubCallbackUrls(c, 'localhost'), ['http://localhost/api/v1/auth/callback']);
});
