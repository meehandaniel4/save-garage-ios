"""Redneck 'Look 17' hand-built experimental NPC look (1.64.0, redneck17b-164): a heavily-requested female redneck
ambient ped (model 0x5d4c75e3a4f64366, her look 17 of 20) whose ped-variation data is not on this machine, so
tools/gen_charlooksnpc.py could not build her. She is carried as a hand-made best-effort 'people' look in the
hand-maintained engine/charlooks.py (EXPERIMENTAL), NOT in the generated engine/charlooksnpc.py block, so the
generator stays untouched. Best-effort accuracy is accepted (the hair colour may be wrong or default); safety is not:
the look must apply on the clean own save, write her face and hair only, round-trip byte for byte, be a no-op on a
reapply, and never touch the player's body or any other look. Modelled on test_charlooks_157 and test_lucianpc_162."""
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import unittest

import synth  # noqa: F401  (puts engine on sys.path)
import charlooks as L
import charlooksdata as C
import charlooksnpc as NPC
import featurelib as fl
import test_charlooks_157 as TC

WHO = 'lucia'
PID = 'redneck17b'
LOOK = 0x3db5f65a
FACE = ['9aafe86d', '9a20772d', 'adb206b7', '85b3e49b', 'da4d2c04', 'ed030e9a']
HAIR = ['d0ca3df5', '2610cc2d', 'b729b424']
HEAD = '85b3e49b'
YACHT = 's_f_x_aa_yachtcrewmid_00'          # the existing 'people' look that shares her head 85b3e49b
DEV = pathlib.Path('/home/helm/projects/gta-6-save/saves')


def body_kits(b, who, slot=LOOK):
    return [k for k in TC.kits(b, who, slot) if L.group_of(who, k[0]) == 'body']


class Present(unittest.TestCase):
    def test_offered_as_a_lucia_people_look(self):
        p = L.PRESETS[(WHO, PID)]
        self.assertEqual(p['who'], WHO)
        self.assertEqual(p['kind'], 'people')
        self.assertTrue(p.get('gen'))                     # the page marks it never tested on a console
        self.assertFalse(L.proven(p))
        self.assertIsNone(L.player_confirmed(p))
        self.assertEqual(p['model'], '0x5d4c75e3a4f64366')  # her 64-bit model id as a placeholder; display only
        self.assertNotIn((('jason', PID)), L.PRESETS)       # Lucia only

    def test_not_in_the_generated_block(self):
        """It is a hand-added look, so the generators are untouched (gen_charlooksnpc --check cannot run without the
        game ped data that is absent here; this pins that the look is carried outside both generated modules)."""
        self.assertNotIn(PID, [row[0] for row in NPC.LOOKS])
        self.assertNotIn((WHO, PID), {(d['who'], d['id']) for d in C.PRESETS})

    def test_face_and_hair_kits_are_what_was_set(self):
        p = L.PRESETS[(WHO, PID)]
        self.assertEqual([k for k, _ in p['face']], FACE)
        self.assertEqual([k for k, _ in p['hair']], HAIR)
        self.assertEqual(p['body'], [])                   # a people look: body and outfit are never written
        self.assertEqual(p['outfit'], [])
        self.assertTrue(all(s == L.BASE for _, s in p['face'] + p['hair']))
        # face and hair only: no skin role of her own, so the player's skin stays and no skin toggle is offered
        self.assertFalse(L.own_skin_strips(p))
        self.assertFalse(L.skin_unsure(p))

    def test_catalogue_entry_has_the_experimental_note(self):
        e = next(x for x in L.read(TC.save())['presets'][WHO] if x['id'] == PID)
        self.assertEqual(e['name'], 'Redneck Pool (F)')
        self.assertTrue(e.get('gen'))
        self.assertFalse(e.get('tested'))
        self.assertEqual(e['parts'], ['face', 'hair'])
        self.assertEqual(e['kits'], {'face': 6, 'hair': 3, 'body': 0})
        self.assertIn('lookNote', e)
        self.assertIn('experimental', e['lookNote'])
        self.assertNotIn('—', e['lookNote'])         # no em dash
        self.assertNotIn('–', e['lookNote'])         # no en dash


class Safety(unittest.TestCase):
    """On the small synthetic game-shaped save (nothing here is a real save)."""

    def go(self, b, **c):
        return L.apply(b, {'experimental': True, WHO: c})

    def test_applies_face_and_hair_only(self):
        b = TC.save()
        out, log = self.go(b, preset=PID)
        self.assertEqual(log[0]['parts'], ['face', 'hair'])
        self.assertEqual(log[0]['look'], PID)
        self.assertFalse(log[0]['tested'])
        self.assertFalse(log[0]['confirmed'])
        self.assertTrue(log[0]['experimental'])
        # her face and hair kits are written into the look record
        now = dict(TC.kits(out, WHO, LOOK))
        for k in FACE + HAIR:
            self.assertEqual(now.get(k), L.BASE)
        self.assertEqual(L.now(WHO, L.records(fl.Save(out).text(L.LOOKS), WHO)), PID)

    def test_body_is_not_touched(self):
        b = TC.save()
        out, _ = self.go(b, preset=PID)
        self.assertEqual(body_kits(b, WHO), body_kits(out, WHO))

    def test_reapply_is_a_byte_no_op(self):
        b = TC.save()
        out, _ = self.go(b, preset=PID)
        self.assertEqual(self.go(out, preset=PID), (out, []))

    def test_round_trip_byte_exact(self):
        b = TC.save()
        own = L.read(b)['characters'][WHO]['own']
        out, _ = self.go(b, preset=PID)
        self.assertNotEqual(out, b)
        back, log = self.go(out, restore=own)
        self.assertEqual(back, b)
        self.assertEqual(log[0]['look'], 'restore')
        self.assertEqual(self.go(back, restore=own), (back, []))

    def test_shared_head_disambiguates_from_yacht_crew(self):
        """Her head 85b3e49b is also Yacht Crew Mid (F)'s; now() tells them apart by the share of each look's kits the
        records hold. Her look resolves to her, and the Yacht Crew look still resolves to itself."""
        self.assertIn(HEAD, [k for k, _ in L.PRESETS[(WHO, YACHT)]['face']])
        b = TC.save()
        mine, _ = self.go(b, preset=PID)
        self.assertEqual(L.now(WHO, L.records(fl.Save(mine).text(L.LOOKS), WHO)), PID)
        yacht, _ = self.go(b, preset=YACHT)
        self.assertEqual(L.now(WHO, L.records(fl.Save(yacht).text(L.LOOKS), WHO)), YACHT)

    def test_does_not_disturb_jason_or_other_looks(self):
        b = TC.save()
        out, _ = self.go(b, preset=PID)
        # Jason's look record is untouched when the look is applied to Lucia
        jb = TC.kits(b, 'jason', LOOK)
        jo = TC.kits(out, 'jason', LOOK)
        self.assertEqual(jb, jo)


@unittest.skipUnless((DEV / 'SARC0000').exists(), 'clean own save not on this machine')
class OnCleanOwnSave(unittest.TestCase):
    """The hard safety gate on the clean own save saves/SARC0000 (read only)."""

    def setUp(self):
        self.b = (DEV / 'SARC0000').read_bytes()

    def go(self, b, **c):
        return L.apply(b, {'experimental': True, WHO: c})

    def test_applies_resolves_roundtrips_and_keeps_body(self):
        b = self.b
        self.assertEqual(L.now(WHO, L.records(fl.Save(b).text(L.LOOKS), WHO)), 'own')
        before_body = body_kits(b, WHO)
        out, log = self.go(b, preset=PID)
        self.assertEqual(log[0]['parts'], ['face', 'hair'])
        self.assertEqual(L.now(WHO, L.records(fl.Save(out).text(L.LOOKS), WHO)), PID)
        # the player's own body kits are unchanged
        self.assertEqual(before_body, body_kits(out, WHO))
        # a second apply is a byte no-op
        self.assertEqual(self.go(out, preset=PID), (out, []))
        # the kept copy puts the save back byte for byte
        own = L.read(b)['characters'][WHO]['own']
        back, rlog = self.go(out, restore=own)
        self.assertEqual(back, b)
        self.assertEqual(rlog[0]['look'], 'restore')

    def test_other_characters_and_sections_untouched(self):
        b = self.b
        out, _ = self.go(b, preset=PID)
        s0, s1 = fl.Save(b), fl.Save(out)
        edited = {s0.index(L.LOOKS)}
        # 1.64.0: a hair-bearing look cuts the barber row, so the inventory section may change too; everything else
        # must be identical
        import money
        edited.add(s0.index(money.SEC_INV))
        self.assertEqual(len(s0.secs), len(s1.secs))
        for i, (x, y) in enumerate(zip(s0.secs, s1.secs)):
            if i not in edited:
                self.assertEqual(x, y, 'section %d changed unexpectedly' % i)


if __name__ == '__main__':
    unittest.main()
