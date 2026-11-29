import unittest

import garde_vpn


class AnalyseTests(unittest.TestCase):
    def test_connexion_vpn_windows(self):
        self.assertEqual(garde_vpn.analyser("V:Mon VPN bureau\nA:Intel Wi-Fi|Wi-Fi"), "Mon VPN bureau")

    def test_carte_vpn(self):
        self.assertEqual(garde_vpn.analyser("V:\nA:Intel Wi-Fi|Wi-Fi;WireGuard Tunnel|wg0"), "WireGuard Tunnel")
        self.assertEqual(garde_vpn.analyser("V:\nA:TAP-Windows Adapter V9|Ethernet 2"), "TAP-Windows Adapter V9")

    def test_sans_vpn(self):
        self.assertIsNone(garde_vpn.analyser("V:\nA:Intel Wi-Fi|Wi-Fi;Realtek PCIe|Ethernet"))
        self.assertIsNone(garde_vpn.analyser(""))
        self.assertIsNone(garde_vpn.analyser(None))

    def test_hors_windows_jamais_bloque(self):
        import sys
        if sys.platform != "win32":
            self.assertIsNone(garde_vpn.vpn_actif())


if __name__ == "__main__":
    unittest.main()
