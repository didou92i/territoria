# SPDX-License-Identifier: EUPL-1.2
# SPDX-FileCopyrightText: 2026 Rhiad AZZABI (TerritorIA, SIREN 989 227 731)
"""Démonstration légère (hébergement sans conteneurs) : TerritorIA enchaîne lui-même les étapes des workflows n8n."""
import io
import json
import unittest
from dataclasses import replace
from unittest.mock import patch

import config
import llm_backend
import server
import web
from territoria import comptes, seances
from tests.test_comptes import Base

N8N_INTERDIT = AssertionError('n8n ne doit pas être appelé en orchestration interne')


class ReglageOrchestrationTests(unittest.TestCase):
    def test_n8n_par_defaut(self):
        self.assertEqual(config.charger({}).orchestration, 'n8n')

    def test_interne(self):
        self.assertEqual(config.charger({'TERRITORIA_ORCHESTRATION': 'interne'}).orchestration, 'interne')

    def test_valeur_inconnue_refusee(self):
        with self.assertRaises(ValueError):
            config.charger({'TERRITORIA_ORCHESTRATION': 'zapier'})


class OrchestrationInterneTests(Base):
    def setUp(self):
        super().setUp()
        correctif = patch.object(server, 'REGLAGES', replace(server.REGLAGES, orchestration='interne'))
        correctif.start()
        self.addCleanup(correctif.stop)
        correctif = patch.object(server, 'ouvrir_sans_proxy', side_effect=N8N_INTERDIT)
        correctif.start()
        self.addCleanup(correctif.stop)

    def test_question_sans_n8n(self):
        vus = []

        def chat(donnees, charge):
            vus.append(charge)
            return {'choices': [{'message': {'content': ' Réponse [1]. '}}]}
        with patch.object(llm_backend, 'chat', side_effect=chat):
            self.assertEqual(server.call_n8n([{'role': 'user', 'content': 'Q'}], 'libre', []), 'Réponse [1].')
        self.assertEqual(vus[0]['request']['messages'], [{'role': 'user', 'content': 'Q'}])
        self.assertEqual(vus[0]['provider'], llm_backend.read(server.DATA)['provider'])

    def test_question_cause_du_fournisseur_affichee(self):
        with patch.object(llm_backend, 'chat', side_effect=RuntimeError('Clé API refusée.')), \
                self.assertRaises(RuntimeError) as erreur:
            server.call_n8n([{'role': 'user', 'content': 'Q'}], 'libre', [])
        self.assertEqual(str(erreur.exception), 'Clé API refusée.')

    def test_arrete_sans_n8n_enchaine_les_etapes_du_workflow(self):
        ordre = []
        preparee = {'request': {'model': 'm', 'messages': []}, 'etat': 'prepare'}
        completion = {'choices': [{'message': {'content': '{}'}}]}

        def etape(nom, sortie):
            def appel(entree, *_):
                ordre.append((nom, entree))
                return sortie
            return appel

        def chat(donnees, charge):
            ordre.append(('chat', charge))
            return completion
        arretes = server.arretes
        with patch.object(arretes, 'verify_reference'), patch.object(arretes, 'clean_input', return_value={'demande': 'x'}), \
                patch.object(arretes, 'analyze', side_effect=etape('analyser', {'analyse': 1})), \
                patch.object(arretes, 'enrich', side_effect=etape('sources', {'sources': 1})), \
                patch.object(arretes, 'prepare', side_effect=etape('preparer', preparee)), \
                patch.object(llm_backend, 'chat', side_effect=chat), \
                patch.object(arretes, 'finish', side_effect=etape('finaliser', {'id': 'd' * 32})):
            self.assertEqual(server.draft_arrete({'demande': 'x'})['id'], 'd' * 32)
        fournisseur = llm_backend.read(server.DATA)['provider']
        self.assertEqual([nom for nom, _ in ordre], ['analyser', 'sources', 'preparer', 'chat', 'finaliser'])
        self.assertEqual(ordre[0][1], {'demande': 'x'})
        self.assertEqual(ordre[1][1], {'analyse': 1})
        self.assertEqual(ordre[2][1], {'sources': 1})
        self.assertEqual(ordre[3][1], {'request': preparee['request'], 'provider': fournisseur})
        self.assertEqual(ordre[4][1], {'prepared': preparee | {'provider': fournisseur}, 'completion': completion})

    def test_revision_du_retrait_depuis_la_conversation_et_dans_le_word(self):
        import demo
        from docx import Document

        demo.installer(server.DATA)
        mesure = 'Le stationnement est interdit rue des Tilleuls du 7 décembre 2026 à 8 h au 9 décembre 2026 à 18 h.'
        demande = ('Rédige un arrêté temporaire pour la commune de Val-des-Ormes. ' + mesure
                   + ' Les services techniques municipaux posent, entretiennent et retirent la signalisation. '
                   'Arrêté signé par la maire, Mme Anne Fictive. Les véhicules en infraction pourront être mis en fourrière.')
        sortie = {'objet': 'Stationnement rue des Tilleuls', 'considerants': ['Considérant les travaux annoncés,'],
                  'mesures': [mesure]}
        completion = {'choices': [{'message': {'content': json.dumps(sortie)}}]}
        charge = {'assistant': 'arrete', 'mode': 'libre'}
        with patch.object(llm_backend, 'chat', return_value=completion) as modele:
            statut, premier = self.appel('POST', '/api/chat', charge | {'question': demande})
            self.assertEqual(statut, 200, premier)
            statut, suivant = self.appel('POST', '/api/chat', charge | {
                'conversation': premier['conversation'],
                'question': 'Un seul changement : le retrait de la signalisation est confié à l’entreprise Voirie Exemple SARL. '
                            'La pose et l’entretien restent aux services techniques municipaux. Ne change rien d’autre.',
            })
            self.assertEqual(statut, 200, suivant)
        avant = premier['artifact']
        apres = suivant['artifact']
        documents = [a['document'] for a in (avant, apres)]
        clause_avant, clause_apres = [
            next(a['texte'] for a in d['articles'] if a['role'] == 'mise_en_oeuvre') for d in documents
        ]
        self.assertIn('retirée par les services techniques municipaux', clause_avant)
        self.assertEqual(clause_apres, clause_avant.replace('retirée par les services techniques municipaux',
                                                            'retirée par l’entreprise Voirie Exemple SARL'))
        self.assertEqual(clause_apres.count('par les services techniques municipaux'), 2)
        for cle in ('objet', 'visas', 'considerants', 'lieu_date'):
            self.assertEqual(documents[0][cle], documents[1][cle])
        self.assertEqual(*([a for a in d['articles'] if a['role'] != 'mise_en_oeuvre'] for d in documents))
        for acte, clause in ((avant, clause_avant), (apres, clause_apres)):
            statut, word = self.appel('GET', acte['download'])
            self.assertEqual(statut, 200)
            paragraphes = [p.text for p in Document(io.BytesIO(word)).paragraphs]
            self.assertIn(clause, paragraphes)
            self.assertIn('Mme Anne Fictive', paragraphes)
        self.assertTrue(any('mise en fourrière' in v for v in avant['vigilances']))
        modele.assert_called_once()

    def test_consigne_mixte_demande_deux_messages_puis_imperatif_applique(self):
        import demo

        demo.installer(server.DATA)
        mesure = 'Le stationnement est interdit rue des Tilleuls du 7 décembre 2026 à 8 h au 9 décembre 2026 à 18 h.'
        demande = ('Rédige un arrêté temporaire pour la commune de Val-des-Ormes. ' + mesure
                   + ' Les services techniques municipaux posent, entretiennent et retirent la signalisation.')
        sortie = {'objet': 'Stationnement rue des Tilleuls', 'considerants': ['Considérant les travaux annoncés,'],
                  'mesures': [mesure]}
        completion = {'choices': [{'message': {'content': json.dumps(sortie)}}]}
        charge = {'assistant': 'arrete', 'mode': 'libre'}
        with patch.object(llm_backend, 'chat', return_value=completion) as modele:
            premier = self.appel('POST', '/api/chat', charge | {'question': demande})[1]
            statut, mixte = self.appel('POST', '/api/chat', charge | {
                'conversation': premier['conversation'],
                'question': 'Le retrait de la signalisation est confié à l’entreprise Voirie Exemple SARL et décalez le début à 9 h.'})
            self.assertEqual(statut, 200, mixte)
            self.assertEqual(mixte['artifact']['kind'], 'question_arrete')
            self.assertIn('deux messages', mixte['answer'])
            statut, suivant = self.appel('POST', '/api/chat', charge | {
                'conversation': premier['conversation'],
                'question': 'Confiez le retrait de la signalisation à l’entreprise Voirie Exemple SARL. '
                            'La pose et l’entretien restent aux services techniques municipaux.'})
            self.assertEqual(statut, 200, suivant)
        clause_avant, clause_apres = [next(a['texte'] for a in r['artifact']['document']['articles'] if a['role'] == 'mise_en_oeuvre')
                                      for r in (premier, suivant)]
        self.assertEqual(clause_apres, clause_avant.replace('retirée par les services techniques municipaux',
                                                            'retirée par l’entreprise Voirie Exemple SARL'))
        self.assertNotIn('9 h', clause_apres)
        modele.assert_called_once()  # ni la consigne mixte ni la révision ciblée ne relancent la rédaction

    def test_arrete_refuse_cause_affichee(self):
        arretes = server.arretes
        with patch.object(arretes, 'verify_reference'), patch.object(arretes, 'clean_input', return_value={}), \
                patch.object(arretes, 'analyze', side_effect=ValueError('Précisez le lieu.')), \
                self.assertRaises(RuntimeError) as erreur:
            server.draft_arrete({})
        self.assertEqual(str(erreur.exception), 'Précisez le lieu.')

    def test_session_annonce_l_absence_des_seances(self):
        # Démo légère : aucun conteneur de transcription, une séance déposée ne serait jamais transcrite.
        with patch.object(web, 'REGLAGES', replace(web.REGLAGES, orchestration='interne', demonstration=True)):
            self.assertIs(self.appel('GET', '/api/session')[1]['seances'], False)
        self.assertNotIn('seances', self.appel('GET', '/api/session')[1])

    def test_seances_refusees_cote_serveur(self):
        # Masquer la page ne suffit pas : sans transcription, chaque séance garderait jusqu'à 1 Gio d'audio sur le disque.
        seance = 'a' * 32
        with patch.object(web, 'REGLAGES', replace(web.REGLAGES, orchestration='interne')):
            for methode, chemin, corps in (('POST', '/api/seances', {'type': 'conseil'}),
                                           ('GET', f'/api/seances/{seance}', None), ('GET', f'/api/seances/{seance}/audio', None),
                                           ('POST', f'/api/seances/{seance}/audio?rang=0&format=webm', b'x'),
                                           ('POST', f'/api/seances/{seance}/audio/fin', {})):
                with self.subTest(methode=methode, chemin=chemin):
                    self.assertEqual(self.appel(methode, chemin, corps), (404, web.SEANCES_INDISPONIBLES))
            with server.db() as c:
                self.assertEqual(c.execute('SELECT COUNT(*) FROM seances').fetchone()[0], 0)
        self.assertEqual(self.appel('GET', '/api/seances'), (200, {'seances': []}))  # installation normale : inchangé

    def test_une_seance_deja_la_reste_visible_et_supprimable(self):
        # Données venues d'une installation complète : rien ne s'y ajoute, mais on doit pouvoir libérer la place.
        ancienne = seances.creer(server.DB, comptes.IMPLICITE['id'], {'type': 'conseil', 'titre': 'Conseil municipal', 'date': '2026-10-14'})
        with patch.object(web, 'REGLAGES', replace(web.REGLAGES, orchestration='interne')):
            self.assertEqual([s['id'] for s in self.appel('GET', '/api/seances')[1]['seances']], [ancienne])
            self.assertEqual(self.appel('DELETE', f'/api/seances/{ancienne}'), (200, {'supprime': True}))
            self.assertEqual(self.appel('GET', '/api/seances'), (200, {'seances': []}))

    def test_etat_n8n_sans_sonde(self):
        with patch.object(web, 'REGLAGES', replace(web.REGLAGES, orchestration='interne')), \
                patch.object(llm_backend, 'test', return_value={'model_available': True}):
            self.assertTrue(web._statut()['n8n'])


if __name__ == '__main__':
    unittest.main()
