import os
import smtplib
import email.utils
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.mime.application import MIMEApplication
from email.mime.image import MIMEImage

class EmailManager:
    def __init__(self, data_manager=None):
        self.db = data_manager
        self.last_html_body = None

    def get_smtp_config(self):
        """Retrieves SMTP configuration from CONFIGURACION sheet or fallback environment variables."""
        config = {
            'smtp_server': 'smtp.gmail.com',
            'smtp_port': 587,
            'email_user': '',
            'email_password': '',
            'admin_phone': '',
            'sender_name': 'ECONCATIVO S.A.S.',
            'brevo_api_key': ''
        }
        if self.db:
            try:
                cfg_dict = self.db.get_configuracion() if hasattr(self.db, 'get_configuracion') else {}
                config['email_user'] = cfg_dict.get('smtp_email') or cfg_dict.get('correo_empresa') or ''
                config['email_password'] = cfg_dict.get('smtp_password') or cfg_dict.get('clave_gmail') or ''
                config['admin_phone'] = cfg_dict.get('telefono_administracion') or cfg_dict.get('telefono') or ''
                config['brevo_api_key'] = cfg_dict.get('brevo_api_key') or ''
                if cfg_dict.get('nombre_empresa'):
                    config['sender_name'] = cfg_dict.get('nombre_empresa')
            except Exception as e:
                print(f"[EMAIL CONFIG ERROR] {e}")

        # Fallbacks to environment variables if sheet values are missing
        if not config['email_user']:
            config['email_user'] = os.environ.get('SMTP_EMAIL', '')
        if not config['email_password']:
            config['email_password'] = os.environ.get('SMTP_PASSWORD', '')
        if not config['admin_phone']:
            config['admin_phone'] = os.environ.get('ADMIN_PHONE', '')
        if not config['brevo_api_key']:
            config['brevo_api_key'] = os.environ.get('BREVO_API_KEY', '')

        return config

    def _parse_account_details(self, nombre, cbu_alias):
        """Parses pipe-separated CBU string into structured dictionary."""
        details = {
            'nombre': nombre,
            'banco': '',
            'nro_cuenta': '',
            'cbu': '',
            'alias': '',
            'titular': ''
        }
        if not cbu_alias or str(cbu_alias).strip() == '-':
            return details

        cbu_str = str(cbu_alias).strip()
        if '|' in cbu_str:
            parts = [p.strip() for p in cbu_str.split('|')]
            for p in parts:
                if ':' in p:
                    k, v = p.split(':', 1)
                    k_l = k.strip().lower()
                    v_s = v.strip()
                    if 'banco' in k_l:
                        details['banco'] = v_s
                    elif 'cta' in k_l or 'cuenta' in k_l:
                        details['nro_cuenta'] = v_s
                    elif 'cbu' in k_l:
                        details['cbu'] = v_s
                    elif 'alias' in k_l:
                        details['alias'] = v_s
                    elif 'titular' in k_l:
                        details['titular'] = v_s
        else:
            details['cbu'] = cbu_str

        return details

    def get_active_bank_accounts_formatted(self):
        """Fetches active bank accounts and CBUs from Tesorería to build live email text and HTML."""
        accounts_text = []
        accounts_html_list = []

        if self.db:
            try:
                rows = []
                if hasattr(self.db, 'get_sheet_data'):
                    _, rows = self.db.get_sheet_data('TESORERIA')
                for r in rows:
                    nombre = str(self.db._get_row_prop(r, ['Nombre cuenta', 'Cuenta', 'Nombre']) or '').strip()
                    cbu_alias = str(self.db._get_row_prop(r, ['CBU / ALIAS', 'CBU/ALIAS', 'N° Cuenta / CBU / Alias', 'CBU', 'ALIAS']) or '').strip()
                    tipo = str(self.db._get_row_prop(r, ['Tipo']) or 'Banco').strip().lower()
                    estado = str(self.db._get_row_prop(r, ['Estado']) or 'Activa').strip().lower()

                    nomb_l = nombre.lower()
                    is_cash_or_cheque = any(w in nomb_l or w in tipo for w in ['caja', 'efectivo', 'cheque', 'valores'])

                    if nombre and 'activa' in estado and not is_cash_or_cheque:
                        details = self._parse_account_details(nombre, cbu_alias)
                        
                        # Plain text formatting
                        banco_label = f" ({details['banco']})" if details['banco'] else ""
                        txt_line = f"🏦 {nombre}{banco_label}"
                        sub_lines = []
                        if details['nro_cuenta']: sub_lines.append(f"  • N° de Cuenta: {details['nro_cuenta']}")
                        if details['cbu']: sub_lines.append(f"  • CBU: {details['cbu']}")
                        if details['alias']: sub_lines.append(f"  • ALIAS: {details['alias']}")
                        if details['titular']: sub_lines.append(f"  • Titular: {details['titular']}")

                        if sub_lines:
                            txt_line += "\n" + "\n".join(sub_lines)
                        elif cbu_alias and cbu_alias != '-':
                            txt_line += f"\n  • {cbu_alias}"

                        accounts_text.append(txt_line)

                        # HTML formatting
                        h_rows = []
                        if details['nro_cuenta']:
                            h_rows.append(f'<tr><td style="padding: 2px 0; font-weight: bold; width: 130px; color: #475569;">• N° de Cuenta:</td><td>{details["nro_cuenta"]}</td></tr>')
                        if details['cbu']:
                            h_rows.append(f'<tr><td style="padding: 2px 0; font-weight: bold; color: #475569;">• CBU:</td><td style="font-family: monospace; font-weight: bold; color: #0f172a; font-size: 14px;">{details["cbu"]}</td></tr>')
                        if details['alias']:
                            h_rows.append(f'<tr><td style="padding: 2px 0; font-weight: bold; color: #475569;">• ALIAS:</td><td style="font-weight: bold; color: #059669; font-size: 14px;">{details["alias"]}</td></tr>')
                        if details['titular']:
                            h_rows.append(f'<tr><td style="padding: 2px 0; font-weight: bold; color: #475569;">• Titular:</td><td>{details["titular"]}</td></tr>')

                        if not h_rows and cbu_alias and cbu_alias != '-':
                            h_rows.append(f'<tr><td colspan="2" style="padding: 2px 0; font-weight: bold; color: #059669;">• {cbu_alias}</td></tr>')

                        title_str = f'🏦 {nombre}' + (f' <span style="font-size: 13px; font-weight: normal; color: #64748b;">({details["banco"]})</span>' if details['banco'] else '')
                        
                        html_card = f"""
                        <div style="background: #ffffff; border: 1px solid #cbd5e1; border-left: 5px solid #059669; padding: 14px 18px; margin-bottom: 12px; border-radius: 10px; box-shadow: 0 2px 4px rgba(0,0,0,0.03);">
                            <div style="font-size: 15px; font-weight: bold; color: #0f172a; margin-bottom: 6px;">{title_str}</div>
                            <table style="width: 100%; border-collapse: collapse; font-size: 13px; color: #334155;">
                                {"".join(h_rows)}
                            </table>
                        </div>
                        """
                        accounts_html_list.append(html_card)
            except Exception as e:
                print(f"[FETCH BANK ACCOUNTS ERROR] {e}")

        # Fallbacks if none found
        if not accounts_text:
            accounts_text = ["🏦 Banco Galicia Cta Cte\n  • CBU: 0070244920000001234567\n  • ALIAS: ECONCATIVO.GALICIA"]
            accounts_html_list = ["""
            <div style="background: #ffffff; border: 1px solid #cbd5e1; border-left: 5px solid #059669; padding: 14px 18px; margin-bottom: 12px; border-radius: 10px;">
                <div style="font-size: 15px; font-weight: bold; color: #0f172a; margin-bottom: 6px;">🏦 Banco Galicia Cta Cte</div>
                <table style="width: 100%; border-collapse: collapse; font-size: 13px; color: #334155;">
                    <tr><td style="padding: 2px 0; font-weight: bold; width: 130px;">• CBU:</td><td style="font-family: monospace; font-weight: bold; color: #0f172a;">0070244920000001234567</td></tr>
                    <tr><td style="padding: 2px 0; font-weight: bold;">• ALIAS:</td><td style="font-weight: bold; color: #059669;">ECONCATIVO.GALICIA</td></tr>
                </table>
            </div>
            """]

        return "\n\n".join(accounts_text), "".join(accounts_html_list)

    def _normalize_text(self, text_value):
        """Normalizes CRLF/CR line breaks to LF without altering user characters."""
        if text_value is None:
            return ''
        return str(text_value).replace('\r\n', '\n').replace('\r', '\n')

    def build_factura_email_template(self, cliente_nombre, nro_factura, total_factura, message_override=None, return_html=False):
        """Builds standardized corporate HTML & plain text email body with live bank accounts & contact phone.
        If `message_override` differs from the default template, renders the customized text faithfully in HTML
        without overwriting user edits with the hardcoded template.
        """
        cfg = self.get_smtp_config()
        bank_accounts_text, bank_accounts_html = self.get_active_bank_accounts_formatted()
        admin_phone = cfg.get('admin_phone') or '3572-15400000'
        company_email = cfg.get('email_user') or 'administracion@econcativo.com.ar'

        nro_str = f"N° {nro_factura}" if nro_factura else "correspondiente"
        total_str = f"${total_factura:,.2f}".replace(',', 'X').replace('.', ',').replace('X', '.') if isinstance(total_factura, (int, float)) else str(total_factura)

        default_body_text = f"""Estimado/a {cliente_nombre},

Se remite adjunta su factura oficial {nro_str} por un importe total de {total_str}.

💳 DATOS BANCARIOS PARA TRANSFERENCIA / PAGO:
{bank_accounts_text}

📞 CONTACTO DE ADMINISTRACIÓN:
Por cualquier duda, aclaración o envío de comprobantes de pago, podés contactarte con nuestra Administración:
• Teléfono / WhatsApp: {admin_phone}
• Correo Electrónico: {company_email}

Atentamente,
Administración ECONCATIVO S.A.S.
"""

        # Generate Corporate HTML Body for the unedited default template
        import html as _html
        cli_html = _html.escape(str(cliente_nombre or ''), quote=True)
        nro_html = _html.escape(str(nro_str or ''), quote=True)
        tot_html = _html.escape(str(total_str or ''), quote=True)
        phone_html = _html.escape(str(admin_phone or ''), quote=True)
        mail_html = _html.escape(str(company_email or ''), quote=True)
        default_html_body = f"""<!DOCTYPE html>
<html>
<head>
    <meta charset="utf-8">
    <title>Factura de Servicio - ECONCATIVO S.A.S.</title>
</head>
<body style="font-family: 'Segoe UI', Arial, sans-serif; background-color: #f1f5f9; color: #1e293b; margin: 0; padding: 20px;">
    <div style="max-width: 620px; margin: 0 auto; background: #ffffff; border-radius: 16px; overflow: hidden; border: 1px solid #cbd5e1; box-shadow: 0 4px 12px rgba(0,0,0,0.06);">
        
        <!-- Header -->
        <div style="background: #0f172a; padding: 25px 30px; text-align: center; border-bottom: 4px solid #f59e0b;">
            <img src="cid:logo_econcativo" alt="ECONCATIVO S.A.S." style="height: 52px; width: auto; max-width: 220px; display: block; margin: 0 auto 10px auto;">
            <h1 style="color: #ffffff; font-size: 20px; margin: 0; font-weight: 700; letter-spacing: 1px;">ECONCATIVO S.A.S.</h1>
            <div style="color: #94a3b8; font-size: 12px; margin-top: 4px;">Servicios de Transporte &amp; Logística</div>
        </div>

        <!-- Content -->
        <div style="padding: 30px;">
            <div style="font-size: 16px; font-weight: bold; color: #0f172a; margin-bottom: 16px;">
                Estimado/a {cli_html},
            </div>

            <div style="background: #f8fafc; border-left: 4px solid #0284c7; padding: 16px 20px; border-radius: 8px; font-size: 14px; line-height: 1.6; color: #334155; margin-bottom: 24px;">
                Se remite adjunta su factura oficial <strong>{nro_html}</strong> por un importe total de:<br>
                <div style="font-size: 19px; font-weight: bold; color: #059669; background: #ecfdf5; border: 1px solid #a7f3d0; padding: 8px 16px; border-radius: 8px; display: inline-block; margin-top: 10px;">
                    {tot_html}
                </div>
            </div>

            <div style="font-size: 15px; font-weight: bold; color: #0f172a; margin-top: 25px; margin-bottom: 14px; border-bottom: 2px solid #e2e8f0; padding-bottom: 6px;">
                💳 DATOS BANCARIOS PARA TRANSFERENCIA / PAGO:
            </div>
            
            {bank_accounts_html}

            <div style="font-size: 15px; font-weight: bold; color: #0f172a; margin-top: 25px; margin-bottom: 14px; border-bottom: 2px solid #e2e8f0; padding-bottom: 6px;">
                📞 CONTACTO DE ADMINISTRACIÓN:
            </div>
            
            <div style="background: #fffbeb; border: 1px solid #fde68a; padding: 16px; border-radius: 10px; font-size: 13px; color: #78350f; line-height: 1.7;">
                Por cualquier duda, aclaración o envío de comprobantes de pago, podés contactarte con nuestra Administración:<br>
                <strong>• Teléfono / WhatsApp:</strong> {phone_html}<br>
                <strong>• Correo Electrónico:</strong> <a href="mailto:{mail_html}" style="color: #d97706; text-decoration: none; font-weight: bold;">{mail_html}</a>
            </div>
        </div>

        <!-- Footer -->
        <div style="background: #f8fafc; padding: 20px 30px; text-align: center; border-top: 1px solid #e2e8f0; font-size: 12px; color: #64748b; line-height: 1.5;">
            Atentamente,<br>
            <strong style="color: #0f172a; font-size: 13px;">Administración ECONCATIVO S.A.S.</strong><br>
            <span style="font-size: 11px; color: #94a3b8;">Sistema Integral de Gestión Comercial &amp; Logística</span>
        </div>
    </div>
</body>
</html>"""

        override_norm = self._normalize_text(message_override)
        default_norm = self._normalize_text(default_body_text)

        if override_norm.strip():
            body_text = override_norm.strip()
            if body_text == default_norm.strip():
                html_body = default_html_body
            else:
                html_body = self._text_to_html_body(body_text)
        else:
            body_text = default_norm
            html_body = default_html_body

        if return_html:
            return body_text, html_body
        return body_text

    def _text_to_html_body(self, body_text):
        """Converts plain text body into corporate branded HTML layout preserving exact user content,
        paragraphs, line breaks, accents, special characters, and spacing."""
        import html

        normalized = self._normalize_text(body_text)
        lines = normalized.split('\n')
        html_lines = []
        for line in lines:
            escaped_line = html.escape(line, quote=True)
            stripped = line.strip()
            if not stripped:
                html_lines.append('<div style="height: 12px; line-height: 12px;">&nbsp;</div>')
            elif stripped.startswith('💳') or 'DATOS BANCARIOS' in stripped:
                html_lines.append(f'<div style="font-size: 15px; font-weight: bold; color: #0f172a; margin-top: 18px; margin-bottom: 10px; border-bottom: 2px solid #e2e8f0; padding-bottom: 6px; white-space: pre-wrap;">{escaped_line}</div>')
            elif stripped.startswith('📞') or 'CONTACTO DE ADMINISTRACIÓN' in stripped:
                html_lines.append(f'<div style="font-size: 15px; font-weight: bold; color: #0f172a; margin-top: 18px; margin-bottom: 10px; border-bottom: 2px solid #e2e8f0; padding-bottom: 6px; white-space: pre-wrap;">{escaped_line}</div>')
            elif stripped.startswith('🏦'):
                html_lines.append(f'<div style="font-size: 14px; font-weight: bold; color: #0f172a; margin-top: 8px; margin-bottom: 4px; white-space: pre-wrap;">{escaped_line}</div>')
            elif stripped.startswith('•'):
                html_lines.append(f'<div style="margin-left: 12px; font-size: 13px; color: #334155; margin-bottom: 4px; font-weight: 500; white-space: pre-wrap;">{escaped_line}</div>')
            else:
                html_lines.append(f'<div style="font-size: 14px; line-height: 1.6; color: #1e293b; margin-bottom: 4px; white-space: pre-wrap; word-wrap: break-word;">{escaped_line}</div>')

        content_html = "\n".join(html_lines)

        return f"""<!DOCTYPE html>
<html>
<head>
    <meta charset="utf-8">
    <title>Factura de Servicio - ECONCATIVO S.A.S.</title>
</head>
<body style="font-family: 'Segoe UI', Arial, sans-serif; background-color: #f1f5f9; color: #1e293b; margin: 0; padding: 20px;">
    <div style="max-width: 620px; margin: 0 auto; background: #ffffff; border-radius: 16px; overflow: hidden; border: 1px solid #cbd5e1; box-shadow: 0 4px 12px rgba(0,0,0,0.06);">
        <!-- Header -->
        <div style="background: #0f172a; padding: 25px 30px; text-align: center; border-bottom: 4px solid #f59e0b;">
            <img src="cid:logo_econcativo" alt="ECONCATIVO S.A.S." style="height: 52px; width: auto; max-width: 220px; display: block; margin: 0 auto 10px auto;">
            <h1 style="color: #ffffff; font-size: 20px; margin: 0; font-weight: 700; letter-spacing: 1px;">ECONCATIVO S.A.S.</h1>
            <div style="color: #94a3b8; font-size: 12px; margin-top: 4px;">Servicios de Transporte &amp; Logística</div>
        </div>
        <!-- Content -->
        <div style="padding: 26px 30px;">
            {content_html}
        </div>
        <!-- Footer -->
        <div style="background: #f8fafc; padding: 16px 30px; text-align: center; border-top: 1px solid #e2e8f0; font-size: 12px; color: #64748b; line-height: 1.5;">
            <strong style="color: #0f172a; font-size: 13px;">ECONCATIVO S.A.S.</strong><br>
            <span style="font-size: 11px; color: #94a3b8;">Sistema Integral de Gestión Comercial &amp; Logística</span>
        </div>
    </div>
</body>
</html>"""

    def _send_via_brevo_api(self, api_key, sender_email, sender_name, to_email, subject, html_body, body_text, pdf_bytes=None, pdf_filename="Factura_ARCA.pdf"):
        """Sends email via Brevo HTTPS REST API (Port 443), working 100% seamlessly on Render Free Tier."""
        import urllib.request
        import urllib.error
        import json
        import base64

        url = "https://api.brevo.com/v3/smtp/email"
        headers = {
            "accept": "application/json",
            "api-key": api_key.strip(),
            "content-type": "application/json"
        }

        # Embed logo as inline base64 data URI so it always displays cleanly in all mail clients
        base_dir = os.path.dirname(os.path.abspath(__file__))
        logo_path = os.path.join(base_dir, 'static', 'logo.png')
        if os.path.exists(logo_path) and "cid:logo_econcativo" in html_body:
            try:
                with open(logo_path, 'rb') as f_logo:
                    b64_logo = base64.b64encode(f_logo.read()).decode('utf-8')
                html_body = html_body.replace('cid:logo_econcativo', f'data:image/png;base64,{b64_logo}')
            except Exception:
                pass

        payload = {
            "sender": {
                "name": sender_name or "ECONCATIVO S.A.S.",
                "email": sender_email.strip()
            },
            "to": [
                {"email": str(to_email).strip()}
            ],
            "subject": str(subject).strip(),
            "htmlContent": html_body,
            "textContent": body_text
        }

        if pdf_bytes:
            payload["attachment"] = [
                {
                    "name": pdf_filename,
                    "content": base64.b64encode(pdf_bytes).decode('utf-8')
                }
            ]

        try:
            req_data = json.dumps(payload).encode('utf-8')
            req = urllib.request.Request(url, data=req_data, headers=headers, method='POST')
            with urllib.request.urlopen(req, timeout=15) as resp:
                status_code = resp.getcode()
                if status_code in (200, 201, 202):
                    success_msg = f"Factura enviada con éxito a {to_email}" + (" con el PDF adjunto." if pdf_bytes else ".")
                    return {
                        "status": "success",
                        "message": success_msg
                    }
                else:
                    return {
                        "status": "error",
                        "message": f"Respuesta inesperada de Brevo API (código {status_code})."
                    }
        except urllib.error.HTTPError as http_err:
            try:
                err_detail = http_err.read().decode('utf-8')
                err_json = json.loads(err_detail)
                msg = err_json.get('message', err_detail)
            except Exception:
                msg = str(http_err)
            return {
                "status": "error",
                "message": f"Error en la API de Brevo ({http_err.code}): {msg}"
            }
        except Exception as e:
            return {
                "status": "error",
                "message": f"Error de conexión con la API de Brevo: {str(e)}"
            }

    def send_email_with_pdf(self, to_email, subject, body_text, pdf_bytes, pdf_filename="Factura_ARCA.pdf", html_body=None):
        """Sends MIME email via Gmail SMTP or Brevo HTTPS REST API with optional PDF file attached."""
        cfg = self.get_smtp_config()
        sender_email = cfg.get('email_user')
        sender_password = cfg.get('email_password')
        brevo_api_key = cfg.get('brevo_api_key')

        if not to_email or '@' not in str(to_email):
            return {
                "status": "error",
                "message": "El correo electrónico del destinatario no es válido o no está registrado."
            }

        # Normalize plain text and build explicit HTML body (never reuse stale instance state)
        normalized_body_text = self._normalize_text(body_text)
        final_html_body = html_body if html_body else self._text_to_html_body(normalized_body_text)

        # 1. Prioritize HTTP REST API (Brevo) which operates over HTTPS port 443 (never blocked by Render Free)
        if brevo_api_key and str(brevo_api_key).strip():
            return self._send_via_brevo_api(
                api_key=brevo_api_key.strip(),
                sender_email=sender_email or 'administracion.econcativo@gmail.com',
                sender_name=cfg.get('sender_name', 'ECONCATIVO S.A.S.'),
                to_email=to_email,
                subject=subject,
                html_body=final_html_body,
                body_text=normalized_body_text,
                pdf_bytes=pdf_bytes,
                pdf_filename=pdf_filename
            )

        # 2. Fallback to standard SMTP (local development or paid hosting with open port 587)
        if not sender_email or not sender_password:
            return {
                "status": "error",
                "message": "Falta configurar el email de la empresa y la clave de aplicación de Gmail (o la API Key de Brevo para Render gratis)."
            }

        try:
            from email.header import Header
            # Main mixed container
            msg = MIMEMultipart('mixed')
            msg['From'] = sender_email
            msg['Reply-To'] = sender_email
            msg['To'] = str(to_email).strip()
            msg['Subject'] = Header(str(subject).strip(), 'utf-8')
            msg['Date'] = email.utils.formatdate(localtime=True)
            msg['Message-ID'] = email.utils.make_msgid(domain='gmail.com')

            # Related container for HTML + Inline CID images
            msg_related = MIMEMultipart('related')
            
            # Alternative container for plain text and HTML
            msg_alternative = MIMEMultipart('alternative')
            msg_alternative.attach(MIMEText(normalized_body_text, 'plain', 'utf-8'))
            msg_alternative.attach(MIMEText(final_html_body, 'html', 'utf-8'))

            msg_related.attach(msg_alternative)

            # Attach inline Logo CID if file exists
            base_dir = os.path.dirname(os.path.abspath(__file__))
            logo_path = os.path.join(base_dir, 'static', 'logo.png')
            if os.path.exists(logo_path):
                with open(logo_path, 'rb') as img_f:
                    img_bytes = img_f.read()
                img_mime = MIMEImage(img_bytes)
                img_mime.add_header('Content-ID', '<logo_econcativo>')
                img_mime.add_header('Content-Disposition', 'inline', filename='logo.png')
                msg_related.attach(img_mime)

            msg.attach(msg_related)

            # Attach PDF file if provided
            if pdf_bytes:
                part = MIMEApplication(pdf_bytes, Name=pdf_filename)
                part['Content-Disposition'] = f'attachment; filename="{pdf_filename}"'
                msg.attach(part)

            # Connect to Gmail SMTP
            server = smtplib.SMTP(cfg['smtp_server'], cfg['smtp_port'], timeout=15)
            server.starttls()
            server.login(sender_email, sender_password.replace(' ', ''))
            server.sendmail(sender_email, [to_email], msg.as_string())
            server.quit()

            success_msg = f"Factura enviada con éxito a {to_email}" + (" con el PDF adjunto." if pdf_bytes else ".")
            return {
                "status": "success",
                "message": success_msg
            }
        except smtplib.SMTPAuthenticationError:
            return {
                "status": "error",
                "message": "Error de autenticación en Gmail: Verifica que el email y la Contraseña de Aplicación de 16 caracteres en Configuración sean correctos."
            }
        except Exception as e:
            return {
                "status": "error",
                "message": f"Error al enviar el correo: {str(e)}"
            }
