package net.actifmarket.erp;

import android.app.Activity;
import android.content.Intent;
import android.graphics.Color;
import android.net.ConnectivityManager;
import android.net.Network;
import android.net.NetworkCapabilities;
import android.os.Bundle;
import android.view.Gravity;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.TextView;

import com.google.androidbrowserhelper.trusted.LauncherActivity;

/**
 * Porte d'entrée de l'application : si un VPN est actif sur le téléphone, l'application ne s'ouvre pas
 * (aucune communication avec le serveur). Sans VPN, elle ouvre l'application normale.
 * Le serveur refuse en plus le pointage depuis une adresse VPN/proxy : les deux protections se complètent.
 */
public class GardeVpnActivity extends Activity {

    static boolean vpnActif(ConnectivityManager cm) {
        if (cm == null) return false;
        try {
            for (Network n : cm.getAllNetworks()) {
                NetworkCapabilities c = cm.getNetworkCapabilities(n);
                if (c != null && c.hasTransport(NetworkCapabilities.TRANSPORT_VPN)) return true;
            }
        } catch (Exception e) {
            // impossible de savoir : on ne bloque pas à tort
        }
        return false;
    }

    @Override
    protected void onResume() {
        super.onResume();
        verifier();
    }

    private void verifier() {
        ConnectivityManager cm = (ConnectivityManager) getSystemService(CONNECTIVITY_SERVICE);
        if (!vpnActif(cm)) {
            startActivity(new Intent(this, LauncherActivity.class));
            finish();
            return;
        }
        afficherBlocage();
    }

    private void afficherBlocage() {
        LinearLayout racine = new LinearLayout(this);
        racine.setOrientation(LinearLayout.VERTICAL);
        racine.setGravity(Gravity.CENTER);
        racine.setBackgroundColor(Color.parseColor("#f4f5f4"));
        int marge = (int) (24 * getResources().getDisplayMetrics().density);
        racine.setPadding(marge, marge, marge, marge);

        TextView titre = new TextView(this);
        titre.setText("VPN détecté");
        titre.setTextSize(24);
        titre.setTextColor(Color.parseColor("#0f172a"));
        titre.setGravity(Gravity.CENTER);

        TextView texte = new TextView(this);
        texte.setText("Pour des raisons de sécurité et de contrôle de présence, l'application ne s'ouvre pas tant qu'un VPN est actif sur ce téléphone.\n\nDésactivez le VPN, puis appuyez sur « Réessayer ».");
        texte.setTextSize(16);
        texte.setTextColor(Color.parseColor("#334155"));
        texte.setGravity(Gravity.CENTER);
        texte.setPadding(0, marge, 0, marge);

        Button bouton = new Button(this);
        bouton.setText("Réessayer");
        bouton.setOnClickListener(v -> verifier());

        racine.addView(titre);
        racine.addView(texte);
        racine.addView(bouton);
        setContentView(racine);
    }
}
