// SPDX-License-Identifier: EUPL-1.2
// SPDX-FileCopyrightText: 2026 Rhiad AZZABI (TerritorIA, SIREN 989 227 731)
// Écran d'accueil de la démonstration et fenêtre « Logo et collectivité », vus par chaque rôle.
const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');

const application = fs.readFileSync(path.resolve(__dirname, '../../public/app.js'), 'utf8');

function interfaceAccueil({session, identite = {collectivite: '', logo: ''}, reponses = {}} = {}) {
  const ecoutes = {}, elements = new Map(), requetes = [];
  const element = selecteur => {
    if (!elements.has(selecteur)) {
      elements.set(selecteur, {
        selecteur, hidden: true, innerHTML: '', textContent: '', open: false, value: '',
        focus() { this.focusRecu = true; },
        setAttribute() {}, showModal() { this.open = true; },
        classList: {add() {}, remove() {}, toggle() {}},
        querySelector: interne => element(selecteur + ' ' + interne)
      });
    }
    return elements.get(selecteur);
  };
  const document = {
    addEventListener(type, ecoute) { (ecoutes[type] ??= []).push(ecoute); },
    querySelector: element, querySelectorAll: () => [],
    createElement: () => ({click() {}, remove() {}}), body: {append() {}}
  };
  const ctx = vm.createContext({
    document, window: {location: {replace(url) { requetes.push(['navigation', url]); }}},
    setTimeout, clearTimeout,
    fetch: (url, options = {}) => {
      if (url === '/api/session') return new Promise(() => {});  // pas d'initialisation réseau
      requetes.push([url, options.method || 'GET']);
      const [statut, corps] = url === '/api/identite' ? [200, identite] : (reponses[url] || [200, {}]);
      return Promise.resolve({ok: statut < 400, status: statut, json: async () => corps});
    }
  });
  const run = source => vm.runInContext(source, ctx);
  run(application);
  ctx.sessionFictive = session;
  run('state.session=sessionFictive');
  const clic = action => ecoutes.click[0]({target: {closest: () => ({dataset: {action}})}});
  return {run, element, clic, requetes};
}

const DEMONSTRATION = {demonstration: true, fournisseur: 'OpenRouter', version: '0.2.2', mode: 'comptes', utilisateur: null};
const VISITEUR = {id: 'v1', identifiant: 'visiteur-abc', role: 'agent', nom: 'Visiteur'};

test('en démonstration, l’essai sans compte vient avant le formulaire, après les avertissements', () => {
  const ui = interfaceAccueil({session: DEMONSTRATION});
  ui.run("authScreen('connexion')");
  const html = ui.element('#auth').innerHTML;
  const visiteur = html.indexOf('data-action="visiteur"');
  assert.ok(visiteur > 0, 'bouton d’essai sans compte absent');
  assert.ok(html.indexOf('aucune donnée réelle') < visiteur, 'avertissement après le bouton');
  assert.ok(visiteur < html.indexOf('id="login-identifiant"'), 'bouton visiteur sous le formulaire');
  assert.match(html, /<button class="primary-btn"[^>]*data-action="visiteur"/);
  assert.match(html, /<button class="outline-btn auth-connexion" type="submit">Se connecter<\/button>/);
  assert.doesNotMatch(html, /donnés par votre administration\.<\/p>.*data-action="visiteur"/s);
  assert.ok(html.indexOf('id="visiteur-erreur"') > visiteur, 'message d’erreur du visiteur loin du bouton');
  assert.equal(html.match(/aucune donnée réelle/g).length, 1);
  assert.ok(ui.element('#auth [data-action="visiteur"]').focusRecu, 'le focus doit aller au bouton visiteur');
  assert.ok(!ui.element('#auth input').focusRecu, 'le focus ne doit pas faire défiler jusqu’au formulaire');
});

test('hors démonstration, l’écran de connexion ne change pas', () => {
  const ui = interfaceAccueil({session: {mode: 'comptes', utilisateur: null, version: '0.2.2'}});
  ui.run("authScreen('connexion')");
  const html = ui.element('#auth').innerHTML;
  assert.match(html, /<h1>Connexion<\/h1><p>Connectez-vous avec l’identifiant et le mot de passe donnés par votre administration\.<\/p>/);
  assert.doesNotMatch(html, /data-action="visiteur"/);
  assert.match(html, /<button class="primary-btn" type="submit">Se connecter<\/button>/);
  assert.ok(ui.element('#auth input').focusRecu);
});

test('un refus de l’essai sans compte s’affiche juste sous le bouton', async () => {
  const ui = interfaceAccueil({session: DEMONSTRATION,
    reponses: {'/api/session/visiteur': [429, {error: 'Trop de visiteurs en ce moment : réessayez dans une heure.'}]}});
  ui.run("authScreen('connexion')");
  await ui.clic('visiteur');
  assert.equal(ui.element('#visiteur-erreur').textContent, 'Trop de visiteurs en ce moment : réessayez dans une heure.');
  assert.equal(ui.element('#auth-error').textContent, '');
});

test('un visiteur voit la collectivité et le logo sans pouvoir les enregistrer', async () => {
  const ui = interfaceAccueil({session: {...DEMONSTRATION, utilisateur: VISITEUR},
    identite: {collectivite: 'Démoville (commune fictive)', logo: 'abc123'}});
  await ui.run('identityModal()');
  const html = ui.element('#modal-content').innerHTML;
  assert.ok(ui.element('#modal').open);
  assert.doesNotMatch(html, /id="identity-form"|type="submit"|id="identity-file"|clear-logo/);
  assert.match(html, /Démoville \(commune fictive\)/);
  assert.match(html, /<img src="\/api\/identite\/logo\/abc123"/);
  assert.match(html, /Dans la démonstration, la commune fictive et son logo sont fixés\./);
  assert.match(html, /Une collectivité précisée dans votre demande reste prioritaire\./);
  assert.match(html, /data-action="close-modal"[^>]*>Fermer<\/button>/);
});

test('un agent d’une installation voit pourquoi il ne peut rien changer', async () => {
  const ui = interfaceAccueil({session: {mode: 'comptes', version: '0.2.2', utilisateur: {id: 'a1', role: 'agent', nom: 'Agent'}},
    identite: {collectivite: 'Ville exemple', logo: ''}});
  await ui.run('identityModal()');
  const html = ui.element('#modal-content').innerHTML;
  assert.doesNotMatch(html, /id="identity-form"|type="submit"/);
  assert.match(html, /réglés par l’administrateur de TerritorIA/);
  assert.doesNotMatch(html, /démonstration/);
  assert.match(html, /Aucun logo enregistré\./);
});

test('l’administrateur garde le formulaire d’enregistrement', async () => {
  for (const session of [{mode: 'comptes', version: '0.2.2', utilisateur: {id: 'ad', role: 'administrateur', nom: 'Admin'}},
                         {mode: 'local', version: '0.2.2', utilisateur: {implicite: true}}]) {
    const ui = interfaceAccueil({session, identite: {collectivite: 'Ville exemple', logo: ''}});
    await ui.run('identityModal()');
    const html = ui.element('#modal-content').innerHTML;
    assert.match(html, /<form id="identity-form">/);
    assert.match(html, /<button class="primary-btn" type="submit">Enregistrer<\/button>/);
    assert.match(html, /id="identity-file"/);
  }
});
