import bcrypt
import mysql.connector
from mysql.connector import Error
from flask import Flask, render_template, request, jsonify, session, redirect, url_for, flash
import os
from datetime import datetime
from werkzeug.utils import secure_filename
import jinja2
import random
from functools import wraps
import pandas as pd
from werkzeug.security import generate_password_hash


# Configuración de subida
UPLOAD_FOLDER_EMPRESA = 'static/uploads/empresas/'
ALLOWED_EXTENSIONS = {'png', 'jpg', 'jpeg', 'gif', 'webp'}



def allowed_file(filename):
    return '.' in filename and \
           filename.rsplit('.', 1)[1].lower() in ALLOWED_EXTENSIONS

def login_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if 'user_id' not in session:
            return redirect(url_for('index'))
        return f(*args, **kwargs)
    return decorated_function

app = Flask(__name__)
app.config['UPLOAD_FOLDER'] = os.path.join('static', 'uploads', 'aportes_extras')
app.secret_key = 'apolink_secret_key_99'
app.config['UPLOAD_FOLDER_EMPRESA'] = UPLOAD_FOLDER_EMPRESA


BASE_DIR = os.path.abspath(os.path.dirname(__file__))

# --- CONFIGURACIÓN DE LA BASE DE DATOS ---------------------------------------------------------------------------------
def conectar_bd():
    try:
        conexion = mysql.connector.connect(
            host='75.102.57.198',
            user='xlikqebq_systemGes',
            password='FqwsLR[c_AX~',
            database='xlikqebq_apolink',
            charset='utf8'
        )
        return conexion
    except Error as e:
        print(f"🔥 Error al conectar a MariaDB: {e}")
        return None
    

# --- FILTRO PERSONALIZADO PARA DINERO (BLINDADO) -----------------------------------------------------------------------------
@app.template_filter('formato_pesos')
def formato_pesos(valor):
    # Si el valor es de tipo Undefined (no existe en el HTML) o None, retorna $0
    if isinstance(valor, jinja2.Undefined) or valor is None:
        return "$0"
    try:
        return f"${int(float(valor)):,}".replace(",", ".")
    except (ValueError, TypeError):
        return "$0"

# --- RUTA PRINCIPAL (LOGIN) ------------------------------------------------------------------------------------------------
@app.route('/', methods=['GET', 'POST'])
def index():
    error = None
    alumnos = []
    
    if request.method == 'POST':
        colegio_id = request.form.get('colegio_id')
        perfil = request.form.get('perfil')
        password_candidata = request.form.get('password')
        identificador = request.form.get('rut') if perfil == 'apoderado' else request.form.get('email')
        
        db = conectar_bd()
        if db:
            try:
                cursor = db.cursor(dictionary=True)
                query = """
                    SELECT u.* FROM users u
                    INNER JOIN user_colegio uc ON u.id = uc.user_id
                    WHERE (u.rut = %s OR u.email = %s) 
                    AND u.rol = %s AND uc.colegio_id = %s
                """
                cursor.execute(query, (identificador, identificador, perfil, colegio_id))
                usuario = cursor.fetchone()

                if usuario:
                    pw_hash = usuario['password'].replace('$2y$', '$2b$').encode('utf-8')
                    if bcrypt.checkpw(password_candidata.encode('utf-8'), pw_hash):
                        session['user_id'] = usuario['id']
                        session['nombre'] = usuario['nombre']
                        session['rol'] = usuario['rol']
                        session['colegio_id'] = colegio_id

                        if perfil == 'apoderado':
                            query_alumnos = """
                                SELECT s.id, s.nombre, s.primer_apellido , s.segundo_apellido
                                FROM students s
                                INNER JOIN alumno_apoderado aa ON s.id = aa.alumno_id
                                WHERE aa.apoderado_id = %s AND s.colegio_id = %s
                            """
                            cursor.execute(query_alumnos, (usuario['id'], colegio_id))
                            lista_alumnos = cursor.fetchall()
                            
                            if not lista_alumnos:
                                error = "No tienes alumnos asociados."
                            elif len(lista_alumnos) == 1:
                                session['alumno_id'] = lista_alumnos[0]['id']
                                return redirect(url_for('dashboard_apoderado'))
                            else:
                                alumnos = lista_alumnos
                        else:
                            return redirect(url_for('dashboard'))
                    else:
                        error = "Contraseña incorrecta."
                else:
                    error = "Usuario no encontrado."
            except Exception as e:
                error = f"Error: {e}"
            finally:
                db.close()
    
    return render_template('index.html', error=error, alumnos=alumnos)

@app.route('/seleccionar_alumno', methods=['POST'])
def seleccionar_alumno():
    alumno_id = request.form.get('alumno_id')
    if alumno_id and 'user_id' in session:
        session['alumno_id'] = alumno_id
        return redirect(url_for('dashboard_apoderado'))
    return redirect(url_for('index'))

# --- DASHBOARD APODERADO --------------------------------------------------------------------------------------------
@app.route('/dashboard_apoderado')
def dashboard_apoderado():
    if 'user_id' not in session: return redirect(url_for('index'))
    
    # --- VALORES DE SEGURIDAD ---
    finanzas = {
        'pagado': 0, 'total_mes': 0, 'pendiente': 0, 'porcentaje': 0,
        'gira_pagado': 0, 'gira_meta': 0, 'gira_pendiente': 0, 'gira_porcentaje': 0,
        'curso_gira_actual': 0, 'curso_gira_meta': 0
    }
    comparativo = {'total_ingresos': 0, 'total_gastos': 0}
    modulos, evaluaciones, gastos, servicios, galerias = [], [], [], [], []
    alumno_data = None

    db = conectar_bd()
    if not db: return "Error de conexión"
    
    try:
        cursor = db.cursor(dictionary=True)
        alumno_id = session.get('alumno_id')

        # 1. Datos del alumno
        cursor.execute("""
            SELECT s.*, c.nombre AS nombre_curso, col.nombre AS nombre_colegio, col.logo_colegio
            FROM students s
            LEFT JOIN cursos c ON s.curso_id = c.id
            LEFT JOIN colegios col ON s.colegio_id = col.id
            WHERE s.id = %s
        """, (alumno_id,))
        alumno_data = cursor.fetchone()

        if alumno_data:
            curso_id = alumno_data['curso_id']
            
            # 2. Módulos activos (Traemos todos para evitar errores de nombre)
            cursor.execute("SELECT modulo FROM curso_modulo WHERE curso_id = %s AND activo = 1", (curso_id,))
            modulos = [m['modulo'].lower().strip() for m in cursor.fetchall()]

            # 3. FINANZAS: CUOTA NORMAL
            if 'pagos' in modulos:
                 cursor.execute("SELECT IFNULL(SUM(monto), 0) as total FROM pagos WHERE alumno_id = %s AND estado = 'aprobado' AND es_cuota_curso = 1", (alumno_id,))
            finanzas['pagado'] = cursor.fetchone()['total']
            meta_cuota = alumno_data.get('cuota_total') or 0
            finanzas['pendiente'] = max(0, meta_cuota - finanzas['pagado'])
            if meta_cuota > 0: finanzas['porcentaje'] = round((finanzas['pagado'] / meta_cuota * 100))

            cursor.execute("""
                               
                SELECT 
                    ((SELECT IFNULL(SUM(monto), 0) FROM pagos WHERE curso_id = %s AND estado = 'aprobado') +
                     (SELECT IFNULL(SUM(ag.monto), 0) FROM aportes_gira ag JOIN students s ON ag.alumno_id = s.id 
                      WHERE s.curso_id = %s AND ag.estado = 'aprobado')) as total_ingresos,
                    (SELECT IFNULL(SUM(monto), 0) FROM gastos WHERE curso_id = %s) as total_gastos
            """, (curso_id, curso_id, curso_id))
            salud = cursor.fetchone()
            if salud:
                comparativo.update(salud)
                if salud['total_ingresos'] > 0:
                    comparativo['porcentaje_gasto'] = min(100, round((salud['total_gastos'] / salud['total_ingresos']) * 100))


            # 4. FINANZAS: GIRA (Aquí corregimos la META)
            # Primero: Traemos la meta oficial del curso desde 'fondos_gira'
            cursor.execute("SELECT IFNULL(monto_meta, 0) as meta, IFNULL(monto_actual, 0) as actual FROM fondos_gira WHERE curso_id = %s", (curso_id,))
            fondos = cursor.fetchone()
            
            # Asignamos la meta de la BD (los 5,000,000 que mencionas)
            if fondos:
                finanzas['curso_gira_meta'] = fondos['meta']
                finanzas['curso_gira_actual'] = fondos['actual']
                # Si no hay meta individual definida, usamos la meta del fondo_gira
                finanzas['gira_meta'] = fondos['meta'] 
            else:
                finanzas['gira_meta'] = 5000000 # Respaldo si no encuentra la tabla

            # Segundo: Aportes del alumno
            cursor.execute("SELECT IFNULL(SUM(monto), 0) as total_alumno FROM aportes_gira WHERE alumno_id = %s AND estado = 'aprobado'", (alumno_id,))
            finanzas['gira_pagado'] = cursor.fetchone()['total_alumno']
            
            # Cálculos finales de la gira
            finanzas['gira_pendiente'] = max(0, finanzas['gira_meta'] - finanzas['gira_pagado'])
            if finanzas['gira_meta'] > 0:
                finanzas['gira_porcentaje'] = round((finanzas['gira_pagado'] / finanzas['gira_meta'] * 100))

            # 5. GALERÍA (Corregido para ser más flexible con el nombre del módulo)
            if any(m in modulos for m in ['galeria', 'galerias', 'galeria-eventos']):
                cursor.execute("""
                    SELECT g.id, g.titulo, g.fecha_creacion,
                    (SELECT ruta_imagen FROM imagenes_galeria WHERE galeria_id = g.id LIMIT 1) as portada
                    FROM galerias g WHERE g.curso_id = %s
                    ORDER BY g.fecha_creacion DESC LIMIT 6
                """, (curso_id,))
                galerias = cursor.fetchall()

            
            # --- 6. GASTOS DEL CURSO ---
            
            if any(m in modulos for m in ['finanzas-publicas', 'gastos', 'egresos', 'finanzas']):
                cursor.execute("""
                    SELECT descripcion, monto, fecha 
                    FROM gastos 
                    WHERE curso_id = %s 
                    ORDER BY fecha DESC 
                    LIMIT 3
                """, (curso_id,))
                gastos = cursor.fetchall()
            
            # 7. Otros (Evaluaciones, Gastos, Servicios)
            if 'eventos-evaluaciones' in modulos:
                cursor.execute("SELECT titulo, descip_corta, fecha FROM eventos WHERE curso_id = %s AND fecha >= CURDATE() ORDER BY fecha ASC LIMIT 5", (curso_id,))
                evaluaciones = cursor.fetchall()
            
            cursor.execute("SELECT id, nombre, descripcion, imagen_principal FROM empresas LIMIT 3")
            servicios = cursor.fetchall()

    except Exception as e:
        print(f"🔥 Error: {e}")
    finally:
        db.close()

    return render_template('apoderados/dashboard_apoderado.html',
                           alumno=alumno_data, modulos=modulos, finanzas=finanzas,
                           comparativo=comparativo, evaluaciones=evaluaciones,
                           gastos=gastos, servicios=servicios, galerias=galerias)

    # ==============================================================================
    #     MÓDULO HISTORIAL DE PAGOS (CUOTAS, EXTRAS Y GIRA)
    # ==============================================================================
@app.route('/historial_pagos')
def historial_pagos():
    if 'user_id' not in session: return redirect(url_for('index'))
    
    alumno_id = session.get('alumno_id')
    db = conectar_bd()
    try:
        cursor = db.cursor(dictionary=True)
        
        # 1. Info del alumno para Sidebar y Encabezado
        cursor.execute("""
            SELECT s.*, c.nombre as nombre_curso, col.nombre as nombre_colegio 
            FROM students s 
            JOIN cursos c ON s.curso_id = c.id 
            JOIN colegios col ON s.colegio_id = col.id 
            WHERE s.id = %s
        """, (alumno_id,))
        alumno_data = cursor.fetchone()

        # 2. Cuotas Mensuales (Tabla pagos - es_cuota_curso = 1)
        cursor.execute("SELECT * FROM pagos WHERE alumno_id = %s AND es_cuota_curso = 1 ORDER BY fecha_pago DESC", (alumno_id,))
        cuotas = cursor.fetchall()

        # 3. APORTES EXTRAS (Usando el nombre real de tu tabla 'aportes')
        cursor.execute("""
            SELECT cantidad AS monto, motivo, fecha, estado 
            FROM aportes 
            WHERE alumno_id = %s 
            ORDER BY fecha DESC
        """, (alumno_id,))
        extras = cursor.fetchall()

        # 4. Gira de Estudio (Tabla aportes_gira)
        cursor.execute("SELECT * FROM aportes_gira WHERE alumno_id = %s ORDER BY fecha DESC", (alumno_id,))
        gira = cursor.fetchall()

        return render_template('apoderados/historial_pagos.html', 
                               alumno=alumno_data, 
                               cuotas=cuotas, 
                               extras=extras, 
                               gira=gira)
    finally:
        db.close()

    # ==============================================================================
    #     MÓDULO CALENDARIO COMPLETO (PÁGINA INDEPENDIENTE)
    # ==============================================================================
@app.route('/calendario')
def calendario():
    if 'user_id' not in session: return redirect(url_for('index'))
    
    alumno_id = session.get('alumno_id')
    db = conectar_bd()
    try:
        cursor = db.cursor(dictionary=True)
        
        # 1. Info del alumno
        cursor.execute("""
            SELECT s.nombre, s.primer_apellido, s.curso_id, c.nombre as nombre_curso, col.nombre as nombre_colegio 
            FROM students s 
            JOIN cursos c ON s.curso_id = c.id 
            JOIN colegios col ON s.colegio_id = col.id 
            WHERE s.id = %s
        """, (alumno_id,))
        alumno = cursor.fetchone()

        # 2. Obtener eventos (Campos reales: id, titulo, fecha, tipo, descripcion, descip_corta)
        cursor.execute("""
            SELECT id, titulo as title, fecha as start, tipo, descripcion, descip_corta 
            FROM eventos 
            WHERE curso_id = %s
        """, (alumno['curso_id'],))
        eventos_raw = cursor.fetchall()

        eventos = []
        for ev in eventos_raw:
            # Asignar colores según el ENUM 'tipo' ('evaluación', 'evento', 'otro')
            color = "#4e73df" # Azul por defecto (evento)
            # Manejamos el texto del enum tal como viene de la BD
            tipo_normalizado = ev['tipo'].lower() if ev['tipo'] else ''
            
            if 'evalua' in tipo_normalizado: color = "#e74a3b" # Rojo (evaluación)
            elif 'otro' in tipo_normalizado: color = "#f6c23e" # Amarillo

            eventos.append({
                'id': ev['id'],
                'title': ev['title'],
                'start': str(ev['start']),
                'backgroundColor': color,
                'borderColor': color,
                'extendedProps': {
                    'tipo': ev['tipo'],
                    'descripcion': ev['descripcion'] or ev['descip_corta'] or 'Sin detalles'
                }
            })

        return render_template('apoderados/calendario.html', alumno=alumno, eventos=eventos)
    finally:
        db.close()


    # ==============================================================================
    #     MÓDULO REGISTRO DE PAGOS (CUOTAS)
    # ==============================================================================
@app.route('/registrar_pago', methods=['POST'])
def registrar_pago():
    if 'user_id' not in session: return redirect(url_for('index'))
    
    try:
        alumno_id = request.form.get('alumno_id')
        tipo_pago = request.form.get('tipo_pago') # 'cuota' o 'gira'
        monto = float(request.form.get('monto'))
        fecha_pago = request.form.get('fecha_pago')
        metodo = request.form.get('metodo')
        num_comprobante = request.form.get('numero_comprobante')
        archivo = request.files.get('archivo_comprobante')

        db = conectar_bd()
        cursor = db.cursor(dictionary=True)

        # Obtener curso_id
        cursor.execute("SELECT curso_id FROM students WHERE id = %s", (alumno_id,))
        curso_id = cursor.fetchone()['curso_id']

        # Procesar archivo
        nombre_final = None
        if archivo:
            nombre_final = f"COMP_{num_comprobante}_{datetime.now().strftime('%Y%m%d%H%M')}.png"
            os.makedirs('static/uploads/comprobantes', exist_ok=True)
            archivo.save(os.path.join('static/uploads/comprobantes', nombre_final))

        if tipo_pago == 'gira':
            # 1. Insertar en aportes_gira
            cursor.execute("""
                INSERT INTO aportes_gira (alumno_id, monto, fecha, estado) 
                VALUES (%s, %s, %s, 'pendiente')
            """, (alumno_id, monto, fecha_pago))
            
            # 2. Actualizar monto_actual en fondos_gira (Sincronización)
            cursor.execute("""
                UPDATE fondos_gira SET monto_actual = monto_actual + %s 
                WHERE curso_id = %s
            """, (monto, curso_id))
        else:
            # Pago de Cuota Normal
            cursor.execute("""
                INSERT INTO pagos (alumno_id, usuario_id, curso_id, monto, fecha_pago, metodo, 
                                   numero_comprobante, archivo_comprobante, estado, es_cuota_curso) 
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 'pendiente', 1)
            """, (alumno_id, session['user_id'], curso_id, monto, fecha_pago, metodo, num_comprobante, nombre_final))

        db.commit()
        return redirect(url_for('dashboard_apoderado'))

    except Exception as e:
        print(f"🔥 Error al registrar: {e}")
        return f"Error: {e}"
    finally:
        db.close()


        # --- REGISTRO DE APORTE GIRA ---
#
@app.route('/registrar_gira', methods=['POST'])
def registrar_gira():
    if 'user_id' not in session: return redirect(url_for('index'))
    
    db = conectar_bd()
    try:
        cursor = db.cursor()
        alumno_id = request.form.get('alumno_id')
        monto = request.form.get('monto') 
        fecha = request.form.get('fecha_pago')
        num_comprobante = request.form.get('numero_comprobante')
        archivo = request.files.get('archivo_comprobante')
        
        # Procesar Archivo con la ruta exacta: static/comprobantes/gira_estudio
        nombre_final = None
        if archivo and archivo.filename != '':
            ext = os.path.splitext(archivo.filename)[1]
            # Nombre único para evitar colisiones
            nombre_final = f"GIRA_{alumno_id}_{datetime.now().strftime('%Y%m%d_%H%M%S')}{ext}"
            
            # Definimos la ruta según tu estructura
            ruta_carpeta = os.path.join('static', 'comprobantes', 'gira_estudio')
            
            # Verificamos si la carpeta existe, si no, la crea
            if not os.path.exists(ruta_carpeta):
                os.makedirs(ruta_carpeta, exist_ok=True)
                
            archivo.save(os.path.join(ruta_carpeta, nombre_final))

        # Inserción en la base de datos (10 campos según tu estructura)
        query = """
            INSERT INTO aportes_gira 
            (alumno_id, monto, fecha, estado, id_aprobador, numero_comprobante, 
             archivo_comprobante, comentario_tesorero, aprobado_por) 
            VALUES (%s, %s, %s, 'pendiente', NULL, %s, %s, NULL, NULL)
        """
        cursor.execute(query, (alumno_id, monto, fecha, num_comprobante, nombre_final))

        # Actualizar pozo común en fondos_gira
        cursor.execute("SELECT curso_id FROM students WHERE id = %s", (alumno_id,))
        curso_id = cursor.fetchone()[0]
        cursor.execute("UPDATE fondos_gira SET monto_actual = monto_actual + %s WHERE curso_id = %s", (monto, curso_id))

        db.commit()
        return redirect(url_for('dashboard_apoderado'))

    except Exception as e:
        print(f"🔥 Error: {e}")
        return f"Error al registrar aporte: {e}"
    finally:
        db.close()
        

# ==============================================================================
# 5. MÓDULO LISTA COMPLETA DEL CURSO (PÁGINA INDEPENDIENTE)
# ==============================================================================

@app.route('/lista_curso')
def lista_curso():
    if 'user_id' not in session: return redirect(url_for('index'))
    
    pagina = request.args.get('pagina', 1, type=int)
    por_pagina = 12
    offset = (pagina - 1) * por_pagina
    alumno_id = session.get('alumno_id')
    
    db = conectar_bd()
    try:
        cursor = db.cursor(dictionary=True)
        
        # 1. Traemos la info del alumno para la base (sidebar/header)
        cursor.execute("""
            SELECT s.*, c.nombre as nombre_curso, col.nombre as nombre_colegio, col.logo_colegio 
            FROM students s 
            JOIN cursos c ON s.curso_id = c.id 
            JOIN colegios col ON s.colegio_id = col.id 
            WHERE s.id = %s
        """, (alumno_id,))
        alumno_data = cursor.fetchone()
        
        if not alumno_data: return redirect(url_for('index'))

        # 2. Contar alumnos para la paginación
        cursor.execute("SELECT COUNT(*) as total FROM students WHERE curso_id = %s AND activo = 1", (alumno_data['curso_id'],))
        total_alumnos = cursor.fetchone()['total']
        total_paginas = (total_alumnos + por_pagina - 1) // por_pagina

        # 3. Consulta de la lista
        query = """
            SELECT s.*,
                (SELECT GROUP_CONCAT(
                    CONCAT(u.nombre, ' (', IFNULL(u.telefono, 'S/N'), ')') 
                    SEPARATOR ' / '
                ) 
                FROM users u 
                JOIN alumno_apoderado aa ON u.id = aa.apoderado_id 
                WHERE aa.alumno_id = s.id) as apoderados
            FROM students s
            WHERE s.curso_id = %s AND s.activo = 1
            ORDER BY s.primer_apellido ASC
            LIMIT %s OFFSET %s
        """
        cursor.execute(query, (alumno_data['curso_id'], por_pagina, offset))
        compañeros = cursor.fetchall()

        # IMPORTANTE: Enviamos 'alumno' para que la base lo reconozca
        return render_template('apoderados/lista_curso.html', 
                               alumno=alumno_data, 
                               alumnos=compañeros, 
                               pagina_actual=pagina, 
                               total_paginas=total_paginas)
    finally:
        db.close()


# ==============================================================================
#  MÓDULO INGRESO APORTES EXTRAS
# ==============================================================================

# --- RUTA 1: VISTA PRINCIPAL ---
@app.route('/aportes_extras')
def aportes_extras():
    if 'user_id' not in session:
        return redirect(url_for('login'))
    
    id_alumno = session.get('alumno_id')
    page = request.args.get('page', 1, type=int)
    per_page = 8
    offset = (page - 1) * per_page

    db = conectar_bd()
    cursor = db.cursor(dictionary=True)

    try:
        # 1. Datos del alumno
        cursor.execute("SELECT nombre FROM students WHERE id = %s", (id_alumno,))
        alumno = cursor.fetchone()

        # 2. Paginación
        cursor.execute("SELECT COUNT(*) as total FROM aportes WHERE alumno_id = %s", (id_alumno,))
        total_records = cursor.fetchone()['total']
        total_pages = (total_records + per_page - 1) // per_page if total_records > 0 else 1

        # 3. Consulta de Tabla
        cursor.execute("""
            SELECT id, motivo, cantidad, fecha, estado, archivo_comprobante , comentario_tesorero
            FROM aportes 
            WHERE alumno_id = %s 
            ORDER BY fecha DESC 
            LIMIT %s OFFSET %s
        """, (id_alumno, per_page, offset))
        aportes_lista = cursor.fetchall()

        
        print(f"DEBUG: {aportes_lista}") # Mira tu terminal negra/consola cuando cargues la página

        # 4. Consulta Gráfico (Doble % para DATE_FORMAT)
        cursor.execute("""
        SELECT 
            DATE_FORMAT(fecha, '%Y-%m') as mes_id, 
            DATE_FORMAT(fecha, '%b %Y') as mes_nombre, 
            SUM(cantidad) as total 
            FROM aportes 
            WHERE alumno_id = %s AND estado = 'aprobado'
            GROUP BY mes_id 
            ORDER BY mes_id ASC
        """, (id_alumno,))
        
        resultados = cursor.fetchall()
        
        # Si no hay datos, enviamos listas vacías para que el gráfico no rompa la página
        labels_grafico = [r['mes_nombre'] for r in resultados]
        values_grafico = [float(r['total']) for r in resultados]

        return render_template('apoderados/aportes_extras.html', 
                               alumno=alumno,
                               aportes=aportes_lista, 
                               labels=labels_grafico, 
                               valores=values_grafico,
                               page=page,
                               total_pages=total_pages)
    finally:
        db.close()

# --- RUTA 2: ELIMINAR (AFUERA de la función anterior) ---
@app.route('/eliminar_aporte/<int:id>')
def eliminar_aporte(id):
    if 'user_id' not in session: return redirect(url_for('login'))
    
    try:
        db = conectar_bd()
        cursor = db.cursor()
        # Primero podrías buscar el nombre del archivo para borrarlo físicamente si quieres
        cursor.execute("DELETE FROM aportes WHERE id = %s", (id,))
        db.commit()
        db.close()
        flash('El registro ha sido <b>ELIMINADO</b> correctamente.', 'success')
    except Exception as e:
        flash('No se pudo eliminar el registro.', 'error')
    return redirect(url_for('aportes_extras'))

# --- RUTA 3: SUBIR APORTE EXTRA---
@app.route('/subir_aporte', methods=['POST'])
def subir_aporte():
    id_alumno = session.get('alumno_id')
    if not id_alumno:
        return redirect(url_for('login'))

    try:
        # 1. Obtener datos del formulario
        motivo = request.form.get('motivo')
        cantidad_raw = request.form.get('cantidad', '0')
        cantidad = int(''.join(filter(str.isdigit, cantidad_raw)))
        archivo = request.files.get('comprobante')

        if not archivo or archivo.filename == '':
            flash('Debes subir un comprobante.', 'error')
            return redirect(url_for('aportes_extras'))

        # 2. Guardar el archivo físicamente
        ext = archivo.filename.rsplit('.', 1)[1].lower()
        nuevo_nombre = f"{id_alumno}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.{ext}"
        archivo.save(os.path.join(app.config['UPLOAD_FOLDER'], nuevo_nombre))

        # 3. Guardar en la base de datos usando TU función conectar_bd
        db = conectar_bd() # <--- Llamamos a tu función de conexión
        if db:
            cursor = db.cursor()
            sql = """
                INSERT INTO aportes (alumno_id, motivo, cantidad, fecha, estado, archivo_comprobante)
                VALUES (%s, %s, %s, %s, %s, %s)
            """
            # Usamos datetime.now() para fecha y hora
            valores = (id_alumno, motivo, cantidad, datetime.now(), 'pendiente', nuevo_nombre)
            
            cursor.execute(sql, valores)
            db.commit()
            cursor.close()
            db.close()
            
            flash('¡Comprobante enviado con éxito!', 'success')
        else:
            flash('Error de conexión a la base de datos.', 'error')

    except Exception as e:
        print(f"❌ Error al subir aporte: {str(e)}")
        flash('Hubo un problema al procesar el archivo.', 'error')

    return redirect(url_for('aportes_extras'))

# --- RUTA 4: EDITAR (AFUERA de la función anterior) ---
@app.route('/editar_aporte', methods=['POST'])
def editar_aporte():
    if 'user_id' not in session:
        return redirect(url_for('login'))
    
    # 1. Capturar datos del formulario
    id_aporte = request.form.get('id')
    id_aporte = request.form.get('id')
    nuevo_motivo = request.form.get('motivo')
    
    # Convertimos a float y luego a int para eliminar cualquier ".00"
    nueva_cantidad = int(float(request.form.get('cantidad', 0)))

    nuevo_archivo = request.files.get('comprobante') # El input file debe llamarse 'comprobante'

    db = conectar_bd()
    cursor = db.cursor(dictionary=True)

    try:
        # 2. Verificar existencia y obtener el archivo actual antes de actualizar
        cursor.execute("SELECT archivo_comprobante FROM aportes WHERE id = %s AND estado = 'pendiente'", (id_aporte,))
        aporte_actual = cursor.fetchone()

        if not aporte_actual:
            # Si no existe o ya no está pendiente, no hacemos nada
            return redirect(url_for('aportes_extras'))

        archivo_final = aporte_actual['archivo_comprobante']

        # 3. Validar si el usuario subió un archivo nuevo
        if nuevo_archivo and nuevo_archivo.filename != '':
            # Generar nombre seguro para el nuevo archivo
            nombre_archivo_nuevo = secure_filename(f"edit_id{id_aporte}_{nuevo_archivo.filename}")
            ruta_nueva = os.path.join(app.config['UPLOAD_FOLDER'], nombre_archivo_nuevo)
            
            # Guardar el nuevo archivo físicamente
            nuevo_archivo.save(ruta_nueva)

            # ELIMINAR EL ARCHIVO VIEJO (si existía) para ahorrar espacio
            if aporte_actual['archivo_comprobante']:
                ruta_vieja = os.path.join(app.config['UPLOAD_FOLDER'], aporte_actual['archivo_comprobante'])
                if os.path.exists(ruta_vieja):
                    os.remove(ruta_vieja)
            
            # El nombre que guardaremos en la DB será el nuevo
            archivo_final = nombre_archivo_nuevo

        # 4. Actualizar la base de datos
        cursor.execute("""
            UPDATE aportes 
            SET motivo = %s, 
                cantidad = %s, 
                archivo_comprobante = %s
            WHERE id = %s AND estado = 'pendiente'
        """, (nuevo_motivo, nueva_cantidad, archivo_final, id_aporte))

        db.commit()

    except Exception as e:
        print(f"Error al editar aporte: {e}")
        db.rollback()
    finally:
        db.close()

    return redirect(url_for('aportes_extras'))


# ==============================================================================
#  MÓDULO PAGO DE CUOTAS
# ==============================================================================
@app.route('/pagos_cuotas')
def pagos_cuotas():
    if 'user_id' not in session:
        return redirect(url_for('login'))

    # Obtenemos el ID de la sesión
    alumno_id = session.get('alumno_id')
    meses_es = {
        1: "Enero", 2: "Febrero", 3: "Marzo", 4: "Abril",
        5: "Mayo", 6: "Junio", 7: "Julio", 8: "Agosto",
        9: "Septiembre", 10: "Octubre", 11: "Noviembre", 12: "Diciembre"
    }
    
    # Inicialización de seguridad para evitar el TypeError
    mis_cuotas = []
    total_pagado = 0
    datos_grafico = [0] * 10

    if alumno_id:
        db = conectar_bd()
        cursor = db.cursor(dictionary=True)
        try:
            # 1. Consulta de cuotas
            query = "SELECT * FROM pagos WHERE alumno_id = %s AND es_cuota_curso = 1 ORDER BY fecha_pago DESC"
            cursor.execute(query, (alumno_id,))
            mis_cuotas = cursor.fetchall()

            # 2. Consulta de total
            query_total = "SELECT SUM(monto) as total FROM pagos WHERE alumno_id = %s AND es_cuota_curso = 1 AND estado = 'aprobado'"
            cursor.execute(query_total, (alumno_id,))
            res = cursor.fetchone()
            if res and res['total'] is not None:
                total_pagado = res['total']

            # 3. Lógica del gráfico
            for cuota in mis_cuotas:
                if cuota['estado'] == 'aprobado' and cuota['fecha_pago']:
                    mes = cuota['fecha_pago'].month
                    if 3 <= mes <= 12:
                        datos_grafico[mes-3] += float(cuota['monto'])

        except Exception as e:
            print(f"Error en la base de datos: {e}")
        finally:
            db.close()
    else:
        print(">>> Alerta: No se encontró alumno_id en la sesión")

        

    # RENDER_TEMPLATE PROTEGIDO
    # Usamos 'or' para asegurar que ninguna variable sea None al llegar al HTML
    return render_template('apoderados/pagos_cuotas.html', 
                           cuotas=mis_cuotas if mis_cuotas else [], 
                           total=total_pagado if total_pagado else 0, 
                           datos_grafico=datos_grafico if datos_grafico else [0]*10,
                           alumno_id=alumno_id if alumno_id else 0,
                           meses=meses_es)

# RUTA PARA PROCESAR EL FORMULARIO (El endpoint que te faltaba)
@app.route('/subir_pago_cuota', methods=['POST'])
def subir_pago_cuota():
    if 'user_id' not in session:
        return redirect(url_for('login'))
        
    if request.method == 'POST':
        motivo = request.form.get('motivo')
        monto = request.form.get('monto') # Viene del input name="monto"
        es_cuota = 1
        archivo = request.files.get('comprobante')
        alumno_id = session.get('alumno_id')
        # Lógica de guardado de archivo (ejemplo rápido)
        nombre_archivo = None
        if archivo:
            nombre_archivo = f"pago_{alumno_id}_{motivo}.jpg" # Simplificado
            archivo.save(os.path.join('static/uploads/cuotas/', nombre_archivo))
            
        db = conectar_bd()
        cursor = db.cursor()
        sql = """INSERT INTO pagos (observacion, monto, es_cuota_curso, estado, archivo_comprobante, alumno_id, usuario_id, fecha_pago) 
                 VALUES (%s, %s, %s, 'pendiente', %s, %s, %s, NOW())"""
        cursor.execute(sql, (motivo, monto, es_cuota, nombre_archivo, alumno_id, session['user_id']))
        db.commit()
        db.close()
        
        flash('Pago de cuota <b>registrado</b> con éxito.', 'success')
        return redirect(url_for('pagos_cuotas'))

UPLOAD_FOLDER = 'static/uploads/cuotas'

@app.route('/editar_pago_cuota', methods=['POST'])
def editar_pago_cuota():
    # 1. Obtener los datos del formulario (los nombres coinciden con el modal)
    pago_id = request.form.get('id')
    nuevo_motivo = request.form.get('observacion')
    nuevo_monto = request.form.get('monto')
    nueva_fecha_str = request.form.get('fecha_pago') # Capturamos la fecha
    archivo = request.files.get('comprobante')

    # 2. Buscar el registro en la base de datos
    pago = PagoCuota.query.get(pago_id) # Ajusta 'PagoCuota' al nombre de tu modelo

    if not pago:
        flash('El registro no existe.', 'error')
        return redirect(url_for('pagos_cuotas'))

    try:
        # 3. Actualizar campos básicos
        pago.motivo = nuevo_motivo
        pago.monto = float(nuevo_monto)
    
        if nueva_fecha_str:
            pago.fecha_pago = datetime.strptime(nueva_fecha_str, '%Y-%m-%d').date()


        # 4. Procesar el archivo (solo si el usuario subió uno nuevo)
        if archivo and archivo.filename != '':
            # Eliminar el archivo antiguo si existe para ahorrar espacio
            if pago.archivo_comprobante:
                ruta_antigua = os.path.join(app.config['UPLOAD_FOLDER'], pago.archivo_comprobante)
                if os.path.exists(ruta_antigua):
                    os.remove(ruta_antigua)

            # Guardar el nuevo archivo
            filename = secure_filename(f"pago_{pago_id}_{archivo.filename}")
            archivo.save(os.path.join(app.config['UPLOAD_FOLDER'], filename))
            pago.archivo_comprobante = filename

        # 5. Guardar cambios en la base de datos
        db.session.commit()
        flash('Pago actualizado correctamente.', 'success')

    except Exception as e:
        db.session.rollback()
        flash(f'Error al actualizar: {str(e)}', 'error')

    return redirect(url_for('pagos_cuotas'))

# ==============================================================================
#  MÓDULO SERVICIOS
# ==============================================================================

@app.route('/servicios')
def ver_servicios():
    page = request.args.get('page', 1, type=int)
    search_query = request.args.get('q', '').strip() # Captura lo que el usuario escribe
    per_page = 6
    offset = (page - 1) * per_page

    conexion = conectar_bd()
    servicios_final = []
    total_paginas = 1

    if conexion:
        try:
            cursor = conexion.cursor(dictionary=True)
            
            # 1. Filtro de búsqueda Base
            # Buscamos en nombre, descripcion, comuna y region
            filtro_sql = ""
            params = []
            if search_query:
                filtro_sql = """ 
                    AND (nombre LIKE %s 
                    OR descripcion LIKE %s 
                    OR comuna LIKE %s 
                    OR region LIKE %s)
                """
                like_str = f"%{search_query}%"
                params = [like_str, like_str, like_str, like_str]

            # 2. OBTENER PATROCINADOS (Siempre activos, pueden filtrarse por búsqueda también)
            sql_p = f"SELECT * FROM empresas WHERE patrocinada = 1 AND activo = 1 {filtro_sql}"
            cursor.execute(sql_p, params)
            todos_p = cursor.fetchall()
            random.shuffle(todos_p)
            top_3 = todos_p[:3]

        # 2. LA PIEZA CLAVE: Cargar campañas para cada empresa
            for s in todos_p:
                cursor.execute("SELECT * FROM campanas WHERE empresa_id = %s", (s['id'],))
                # Guardamos la lista de campañas dentro del diccionario de la empresa
                s['campanas'] = cursor.fetchall()


            # 3. CONTAR TOTAL PARA PAGINACIÓN (Considerando la búsqueda)
            ids_excluidos = [str(s['id']) for s in top_3]
            excluir_sql = f" AND id NOT IN ({','.join(ids_excluidos)})" if ids_excluidos else ""
            
            sql_count = f"SELECT COUNT(*) as total FROM empresas WHERE activo = 1 AND patrocinada = 0 {filtro_sql} {excluir_sql}"
            cursor.execute(sql_count, params)
            total_registros = cursor.fetchone()['total']
            total_paginas = max(1, (total_registros + per_page - 1) // per_page)

            # 4. OBTENER NORMALES PAGINADOS
            sql_o = f"SELECT * FROM empresas WHERE activo = 1 AND patrocinada = 0 {filtro_sql} {excluir_sql} LIMIT %s OFFSET %s"
            # Unimos los parámetros de búsqueda con los de paginación
            cursor.execute(sql_o, params + [per_page, offset])
            otros_paginados = cursor.fetchall()
            
            servicios_final = top_3 + otros_paginados

            # 5. IMPRESIONES
            ids_v = [str(s['id']) for s in servicios_final]
            if ids_v:
                sql_upd = f"UPDATE empresas SET impresiones = impresiones + 1 WHERE id IN ({','.join(ids_v)})"
                cursor.execute(sql_upd)
                conexion.commit()



        except Exception as e:
            print(f"❌ Error buscador: {e}")
        finally:
            cursor.close()
            conexion.close()

    return render_template('apoderados/servicios.html', 
                           servicios=servicios_final, 
                           current_page=page, 
                           total_pages=total_paginas,
                           busqueda=search_query) # Pasamos la búsqueda de vuelta al HTML

# --- REGISTRAR METRICAS -----------
@app.route('/track_evento', methods=['POST'])
def track_evento():
    datos = request.get_json()
    empresa_id = datos.get('empresa_id')
    tipo = datos.get('tipo') # Ej: 'whatsapp'

    conexion = conectar_bd()
    if conexion:
        try:
            cursor = conexion.cursor()
            sql = "INSERT INTO metricas_logs (empresa_id, tipo_evento) VALUES (%s, %s)"
            cursor.execute(sql, (empresa_id, tipo))
            conexion.commit()
            return {"status": "success"}, 200
        except Exception as e:
            return {"status": "error", "message": str(e)}, 500
        finally:
            conexion.close()
    return {"status": "no connection"}, 500

# --- REGISTRAR GUARDA LIKE FOTOS EMPRESAS -----------
# --- OBTENER LIKES DEL USUARIO ACTUAL PARA UNA EMPRESA ---
@app.route('/get_mis_likes/<int:empresa_id>')
def get_mis_likes(empresa_id):
    if 'user_id' not in session:
        return jsonify([])
        
    usuario_id = session['user_id']
    conexion = conectar_bd()
    likes = []
    if conexion:
        try:
            cursor = conexion.cursor(dictionary=True)
            # Buscamos qué fotos de esta empresa ya tienen like de este usuario
            cursor.execute("SELECT foto_key FROM likes_fotos WHERE usuario_id = %s AND empresa_id = %s", 
                           (usuario_id, empresa_id))
            likes = [row['foto_key'] for row in cursor.fetchall()]
        finally:
            conexion.close()
    return jsonify(likes)

# --- ACTIVAR/DESACTIVAR LIKE (TOGGLE) ---
@app.route('/toggle_like', methods=['POST'])
def toggle_like():
    if 'user_id' not in session:
        return {"status": "unauthorized"}, 401
        
    datos = request.get_json()
    empresa_id = datos.get('empresa_id')
    foto_key = datos.get('foto_key')
    usuario_id = session['user_id']

    conexion = conectar_bd()
    if conexion:
        try:
            cursor = conexion.cursor()
            # 1. Verificar si ya existe
            cursor.execute("SELECT id FROM likes_fotos WHERE usuario_id = %s AND empresa_id = %s AND foto_key = %s",
                           (usuario_id, empresa_id, foto_key))
            existe = cursor.fetchone()

            if existe:
                # Si existe, lo quitamos (Dislike)
                cursor.execute("DELETE FROM likes_fotos WHERE id = %s", (existe[0],))
                accion = "removed"
            else:
                # Si no existe, lo agregamos (Like)
                cursor.execute("INSERT INTO likes_fotos (usuario_id, empresa_id, foto_key) VALUES (%s, %s, %s)",
                               (usuario_id, empresa_id, foto_key))
                accion = "added"
            
            conexion.commit()
            return {"status": "success", "action": accion}, 200
        except Exception as e:
            return {"status": "error", "message": str(e)}, 500
        finally:
            conexion.close()
    return {"status": "no connection"}, 500



# ==============================================================================
#  DASHBOARD EMPRESAS
# ==============================================================================

# =======LOGIN==================================================================
@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        email = request.form.get('email')
        password = request.form.get('password')
        
        db = conectar_bd()
        
        cursor = db.cursor(dictionary=True)
        # Buscamos la empresa por email
        cursor.execute("SELECT * FROM empresas WHERE email = %s", (email,))
        empresa = cursor.fetchone()

        if empresa and empresa['password'] == password: # Recuerda usar hashes en producción
            # Guardamos la sesión
            session['empresa_id'] = empresa['id']
            session['nombre_empresa'] = empresa['nombre_empresa']
            
            flash('¡Acceso concedido! Bienvenida ' + empresa['nombre_empresa'], 'success')
            return redirect(url_for('dashboard_empresa'))
        else:
            flash('Credenciales inválidas. Inténtalo de nuevo.', 'danger')
            return redirect(url_for('login'))

    return render_template('empresas/login.html')

# =======DASHBOARD EMPRESA =======================================================
@app.route('/dashboard_empresa')
def dashboard_empresa():
    # Simulamos que la empresa id 5 inició sesión (luego pondremos el login real)
    if 'empresa_id' not in session:
        session['empresa_id'] = 1 # Para pruebas, usamos el ID 1

    emp_id = session['empresa_id']
    conexion = conectar_bd()
    
    if conexion:
        try:
            cursor = conexion.cursor(dictionary=True)
            
            # 1. Obtener datos básicos de la empresa
            cursor.execute("SELECT * FROM empresas WHERE id = %s", (emp_id,))
            empresa = cursor.fetchone()

            # 1. Impresiones de Grid (Cuántas veces apareció en el listado)
            impresiones_grid = empresa.get('impresiones', 0)

            # 2. Contar Vistas (modal_open)
            cursor.execute("SELECT COUNT(*) as total FROM metricas_logs WHERE empresa_id = %s AND tipo_evento = 'modal_open'", (emp_id,))
            vistas = cursor.fetchone()['total']

            # 3. Contar Clics WhatsApp
            cursor.execute("SELECT COUNT(*) as total FROM metricas_logs WHERE empresa_id = %s AND tipo_evento = 'whatsapp'", (emp_id,))
            wsp = cursor.fetchone()['total']

            # 4. Contar Likes Totales
            cursor.execute("SELECT COUNT(*) as total FROM likes_fotos WHERE empresa_id = %s", (emp_id,))
            likes = cursor.fetchone()['total']

            # 5. OBTENER LAS CAMPAÑAS
            # Traemos las campañas de esta empresa para pasarlas al Dashboard
            cursor.execute("SELECT * FROM campanas WHERE empresa_id = %s", (emp_id,))
            mis_campanas = cursor.fetchall()

            mapa_imagenes = {
                            'principal': empresa['imagen_principal'],
                            'secundaria': empresa['imagen_secundaria'],
                            'galeria1': empresa['galeria1'],
                            'galeria2': empresa['galeria2'],
                            'galeria3': empresa['galeria3']
                        }
            # 6. Obtener Likes por cada foto (para saber cuál gusta más)
            cursor.execute("""
                SELECT foto_key, COUNT(*) as total_likes 
                FROM likes_fotos 
                WHERE empresa_id = %s 
                GROUP BY foto_key
            """, (emp_id,))
            registros_likes = cursor.fetchall()

            # 3. Construimos la lista final para el HTML
            fotos_stats = []
            for reg in registros_likes:
                key = reg['foto_key']
                # Solo agregamos a la lista si la foto_key existe en nuestro mapa (evita errores de llaves)
                if key in mapa_imagenes and mapa_imagenes[key]:
                    fotos_stats.append({
                        'foto_key': key,
                        'cantidad': reg['total_likes'],
                        'nombre_archivo': mapa_imagenes[key]
                    })

                # Ordenamos para que las que tienen más likes salgan primero (opcional pero pro)
                fotos_stats = sorted(fotos_stats, key=lambda x: x['cantidad'], reverse=True)

            metricas = {
                'vistas': vistas,
                'whatsapp': wsp,
                'likes': likes
            }
            # 1. Clics por Hora (Para saber cuándo están más activos los apoderados)
            cursor.execute("""
                SELECT HOUR(fecha_click) as hora, COUNT(*) as cantidad 
                FROM campana_clics_log 
                WHERE campana_id IN (SELECT id FROM campanas WHERE empresa_id = %s)
                GROUP BY HOUR(fecha_click)
                ORDER BY hora
            """, (emp_id,))
            stats_horas = cursor.fetchall()

            # 2. Clics por Día de la Semana (Para saber qué días rinde más la publicidad)
            cursor.execute("""
                SELECT DAYNAME(fecha_click) as dia, COUNT(*) as cantidad 
                FROM campana_clics_log 
                WHERE campana_id IN (SELECT id FROM campanas WHERE empresa_id = %s)
                GROUP BY DAYNAME(fecha_click)
            """, (emp_id,))
            stats_dias = cursor.fetchall()

            vistas = metricas['vistas']
            clics_totales = sum(c['clics'] for c in mis_campanas)
            # Forzamos a que la división sea decimal
            ctr = (float(clics_totales) / vistas * 100) if vistas > 0 else 0

            # --- Lógica de Tips Basada en Datos ---
            if ctr >= 50:
                mensaje_tip = "¡Increíble! Tu promoción es un imán de clientes. No toques nada, ¡está funcionando perfecto!"
                color_tip = "success" # Verde
            elif ctr >= 10:
                mensaje_tip = "Buen trabajo. Tu oferta es atractiva. Prueba subir fotos de mejor calidad para atraer a más gente al perfil."
                color_tip = "primary" # Azul
            elif ctr > 0:
                mensaje_tip = "Tu promo tiene clics, pero podrías mejorar el título para que sea más irresistible."
                color_tip = "warning" # Amarillo
            else:
                mensaje_tip = "Parece que tu promoción no está recibiendo clics. ¡Prueba ofreciendo un descuento exclusivo para padres!"
                color_tip = "danger" # Rojo
           

            return render_template('empresas/dashboard_empresa.html', empresa=empresa, metricas=metricas, fotos_stats=fotos_stats,
                                   mensaje_tip=mensaje_tip, color_tip=color_tip, campanas=mis_campanas,
                                    vistas=vistas, impresiones_grid=impresiones_grid, ctr=round(ctr, 2))
            
        finally:
            conexion.close()
    
    return "Error de conexión"

@app.route('/empresa/perfil')
def editar_perfil_empresa():
    emp_id = session.get('empresa_id')
    conexion = conectar_bd()
    cursor = conexion.cursor(dictionary=True)
    
    # Datos de la empresa
    cursor.execute("SELECT * FROM empresas WHERE id = %s", (emp_id,))
    empresa = cursor.fetchone()
    
    # Sus campañas (traemos todas)
    cursor.execute("SELECT * FROM campanas WHERE empresa_id = %s", (emp_id,))
    campanas = cursor.fetchall()
    
    conexion.close()
    return render_template('empresas/editar_perfil.html', empresa=empresa, campanas=campanas)

@app.route('/empresa/actualizar', methods=['POST'])
def actualizar_perfil_empresa():
    if 'empresa_id' not in session: return redirect(url_for('login_empresa'))

    emp_id = session['empresa_id']
    nombre = request.form.get('nombre')
    descripcion = request.form.get('descripcion')
    whatsapp = request.form.get('whatsapp')
    web = request.form.get('web')

    conexion = conectar_bd()
    cursor = conexion.cursor()

    # MANEJO DE IMAGEN (Foto Principal)
    if 'foto_principal' in request.files:
        file = request.files['foto_principal']
        if file and allowed_file(file.filename):
            # Creamos un nombre único: empresa_1_principal.jpg
            extension = file.filename.rsplit('.', 1)[1].lower()
            filename = f"empresa_{emp_id}_principal.{extension}"
            
            # Guardar físicamente el archivo
            file.save(os.path.join(app.config['UPLOAD_FOLDER'], filename))
            
            # Actualizar el nombre en la Base de Datos
            cursor.execute("UPDATE empresas SET foto_principal = %s WHERE id = %s", (filename, emp_id))

    campos_galeria = ['galeria1', 'galeria2', 'galeria3']
            
    for campo in campos_galeria:
        if campo in request.files:
            file = request.files[campo]
        if file and allowed_file(file.filename):
            extension = file.filename.rsplit('.', 1)[1].lower()
            # Nombre: empresa_1_galeria1.jpg
            filename = f"empresa_{emp_id}_{campo}.{extension}"
                        
            file.save(os.path.join(app.config['UPLOAD_FOLDER'], filename))
                        
            # Actualizar el campo correspondiente en la DB
            query_gal = f"UPDATE empresas SET {campo} = %s WHERE id = %s"
            cursor.execute(query_gal, (filename, emp_id))

    # Actualizar datos de texto
    query = """
        UPDATE empresas 
        SET nombre = %s, descripcion = %s, whatsapp = %s, web = %s 
        WHERE id = %s
    """
    cursor.execute(query, (nombre, descripcion, whatsapp, web, emp_id))
    
    conexion.commit()
    conexion.close()

    flash('¡Perfil actualizado con éxito!', 'success') # Mensaje de éxito
    return redirect(url_for('editar_perfil_empresa'))

@app.route('/empresa/guardar_campana', methods=['POST'])
def guardar_campana():
    if 'empresa_id' not in session: return redirect(url_for('login_empresa'))
    
    emp_id = session['empresa_id']
    camp_id = request.form.get('campana_id')
    titulo = request.form.get('titulo')
    descripcion = request.form.get('descripcion')
    
    conexion = conectar_bd()
    cursor = conexion.cursor()
    
    # Manejo de la imagen de la campaña
    filename = None
    if 'imagen_campana' in request.files:
        file = request.files['imagen_campana']
        if file and allowed_file(file.filename):
            extension = file.filename.rsplit('.', 1)[1].lower()
            # Nombre único: campana_empresaID_slot.jpg
            slot = request.form.get('slot')
            filename = f"campana_{emp_id}_{slot}.{extension}"
            file.save(os.path.join('static/uploads/campanas/', filename))

    if camp_id: # Si existe, actualizamos
        if filename:
            query = "UPDATE campanas SET titulo=%s, descripcion=%s, imagen_campana=%s WHERE id=%s AND empresa_id=%s"
            cursor.execute(query, (titulo, descripcion, filename, camp_id, emp_id))
        else:
            query = "UPDATE campanas SET titulo=%s, descripcion=%s WHERE id=%s AND empresa_id=%s"
            cursor.execute(query, (titulo, descripcion, camp_id, emp_id))
    else: # Si no existe, creamos una nueva
        query = "INSERT INTO campanas (empresa_id, titulo, descripcion, imagen_campana) VALUES (%s, %s, %s, %s)"
        cursor.execute(query, (emp_id, titulo, descripcion, filename))

    conexion.commit()
    conexion.close()
    flash('Campaña guardada correctamente', 'success')
    return redirect(url_for('editar_perfil_empresa'))


@app.route('/track_campana/<int:campana_id>')
def track_campana(campana_id):
    conexion = conectar_bd()
    cursor = conexion.cursor(dictionary=True)
    
    # 1. Registramos el clic en el log (guarda fecha y hora automáticamente)
    cursor.execute("INSERT INTO campana_clics_log (campana_id) VALUES (%s)", (campana_id,))
    
    # 2. Sumamos al contador general para visualización rápida
    cursor.execute("UPDATE campanas SET clics = clics + 1 WHERE id = %s", (campana_id,))
    
    # 3. Buscamos el WhatsApp para redirigir
    cursor.execute("""
        SELECT c.titulo, e.whatsapp 
        FROM campanas c 
        JOIN empresas e ON c.empresa_id = e.id 
        WHERE c.id = %s
    """, (campana_id,))
    dato = cursor.fetchone()
    
    conexion.commit()
    conexion.close()
    
    # Redirección final a WhatsApp
    mensaje = f"Hola! Me interesa la promo: {dato['titulo']} (Vista en Apolink)"
    return redirect(f"https://wa.me/{dato['whatsapp'].replace(' ', '')}?text={mensaje}")




# ==============================================================================
#  DASHBOARD EMPRESAS
# ==============================================================================

# ======= ADMIN COLEGIOS ==================================================================

@app.route('/admin/colegios')
@app.route('/admin_colegios')
def admin_colegios():
    db = conectar_bd()
    cursor = db.cursor(dictionary=True)
    
    # Parámetros de búsqueda y paginación
    search_query = request.args.get('q', '').strip()
    page = request.args.get('page', 1, type=int)
    per_page = 10  # Colegios por página
    offset = (page - 1) * per_page

    try:
        # 1. Query para contar el TOTAL (para la paginación)
        count_sql = "SELECT COUNT(*) as total FROM colegios"
        if search_query:
            count_sql += f" WHERE nombre LIKE '%{search_query}%' OR direccion LIKE '%{search_query}%'"
        
        cursor.execute(count_sql)
        total_colegios = cursor.fetchone()['total']
        total_pages = (total_colegios + per_page - 1) // per_page

        # 2. Query Principal con Filtro, Agrupación y LIMIT
        main_sql = """
            SELECT 
                c.id, c.nombre, c.logo_colegio, c.direccion, c.phone,
                (SELECT COUNT(*) FROM students s WHERE s.colegio_id = c.id) as total_students,
                COUNT(CASE WHEN u.ultimo_perfil = 'apoderado' THEN 1 END) as total_apoderados,
                COUNT(CASE WHEN u.ultimo_perfil = 'tesorero' THEN 1 END) as total_tesoreros,
                COUNT(CASE WHEN u.ultimo_perfil = 'admin_curso' THEN 1 END) as total_admin_curso
            FROM colegios c
            LEFT JOIN user_colegio uc ON c.id = uc.colegio_id
            LEFT JOIN users u ON uc.user_id = u.id
        """
        
        if search_query:
            main_sql += f" WHERE c.nombre LIKE '%{search_query}%' OR c.direccion LIKE '%{search_query}%'"
            
        main_sql += f" GROUP BY c.id ORDER BY c.nombre ASC LIMIT {per_page} OFFSET {offset}"
        
        cursor.execute(main_sql)
        colegios = cursor.fetchall()


    except Exception as e:
        print(f"Error: {e}")
        colegios, total_pages = [], 0
    finally:
        db.close()
    
    return render_template('admin/gestion_colegios.html', 
                           colegios=colegios, 
                           search_query=search_query,
                           page=page,
                           total_pages=total_pages
                            )

# ======= GESTION DE USUARIOS ==================================================================
@app.route('/admin/usuarios')
def admin_usuarios():
    db = conectar_bd()
    cursor = db.cursor(dictionary=True)
    
    search_query = request.args.get('q', '').strip()
    page = request.args.get('page', 1, type=int)
    per_page = 15
    offset = (page - 1) * per_page

    try:
        # Consulta para traer usuarios y el nombre de su colegio
        # Usamos GROUP_CONCAT por si un usuario pertenece a más de un colegio
        query = """
            SELECT 
                u.id, u.nombre, u.email, u.rut, u.telefono, u.ultimo_perfil,
                GROUP_CONCAT(c.nombre SEPARATOR ', ') as colegios_vinculados
            FROM users u
            LEFT JOIN user_colegio uc ON u.id = uc.user_id
            LEFT JOIN colegios c ON uc.colegio_id = c.id
        """
        
        params = []
        if search_query:
            query += " WHERE u.nombre LIKE %s OR u.email LIKE %s OR u.rut LIKE %s"
            params.extend([f"%{search_query}%", f"%{search_query}%", f"%{search_query}%"])
            
        query += " GROUP BY u.id ORDER BY u.id DESC LIMIT %s OFFSET %s"
        params.extend([per_page, offset])

        cursor.execute(query, params)
        usuarios = cursor.fetchall()

        # Contar total para paginación
        cursor.execute("SELECT COUNT(*) as total FROM users")
        total_users = cursor.fetchone()['total']
        total_pages = (total_users + per_page - 1) // per_page

        
        cursor.execute("SELECT id, nombre FROM colegios ORDER BY nombre")
        colegios_list = cursor.fetchall()
        

    except Exception as e:
        print(f"Error en admin_usuarios: {e}")
        usuarios, total_pages = [], 0
    finally:
        db.close()
    
    return render_template('admin/gestion_usuarios.html', 
                           usuarios=usuarios, 
                           search_query=search_query,
                           page=page,
                            colegios_list=colegios_list,
                           total_pages=total_pages
                           )

# ======= ACTUALIZA USUARIOS ==================================================================
@app.route('/admin/usuarios/update', methods=['POST'])
def update_usuario():
    user_id = request.form.get('user_id')
    nombre = request.form.get('nombre')
    email = request.form.get('email')
    rut = request.form.get('rut')
    telefono = request.form.get('telefono')
    ultimo_perfil = request.form.get('ultimo_perfil')
    nueva_password = request.form.get('password') # Campo nuevo

    try:
        db = conectar_bd()
        cursor = db.cursor()
        
        # 1. Actualización de datos básicos
        sql = """
            UPDATE users 
            SET nombre = %s, email = %s, rut = %s, telefono = %s, ultimo_perfil = %s 
            WHERE id = %s
        """
        cursor.execute(sql, (nombre, email, rut, telefono, ultimo_perfil, user_id))

        # 2. Actualización de contraseña (solo si se escribió algo)
        if nueva_password and nueva_password.strip() != "":
            # Si usas hash: hashed_pw = generate_password_hash(nueva_password)
            sql_pw = "UPDATE users SET password = %s WHERE id = %s"
            cursor.execute(sql_pw, (nueva_password, user_id))
            flash("Contraseña actualizada correctamente", "info")

        db.commit()
        db.close()
        flash("Perfil de usuario actualizado con éxito", "success")
    except Exception as e:
        flash(f"Error al actualizar: {e}", "danger")

    return redirect(url_for('admin_usuarios'))

# ======= VINCULAR USUARIO A COLEGIO ==================================================================
@app.route('/admin/usuarios/vincular', methods=['POST'])
def vincular_usuario_colegio():
    user_id = request.form.get('user_id')
    colegio_id = request.form.get('colegio_id')

    try:
        db = conectar_bd()
        cursor = db.cursor()
        
        # Primero verificamos si ya existe el vínculo para no duplicar
        cursor.execute("SELECT * FROM user_colegio WHERE user_id = %s AND colegio_id = %s", (user_id, colegio_id))
        existe = cursor.fetchone()
        
        if not existe:
            sql = "INSERT INTO user_colegio (user_id, colegio_id) VALUES (%s, %s)"
            cursor.execute(sql, (user_id, colegio_id))
            db.commit()
            flash("Usuario vinculado al colegio exitosamente", "success")
        else:
            flash("Este usuario ya está vinculado a ese colegio", "warning")
            
        db.close()
    except Exception as e:
        flash(f"Error al vincular: {e}", "danger")

    return redirect(url_for('admin_usuarios'))

# ======= GESTION ESTUDIANTES ==================================================================

@app.route('/admin/students')
def admin_students():
    db = conectar_bd()
    cursor = db.cursor(dictionary=True)
    
    search_query = request.args.get('q', '').strip()
    colegio_filtro = request.args.get('colegio', '') # Para filtrar por un colegio específico
    page = request.args.get('page', 1, type=int)
    per_page = 15
    offset = (page - 1) * per_page

    try:
        # Query base con JOIN para saber el nombre del colegio de cada alumno
        where_clauses = []
        params = []

        if search_query:
            where_clauses.append("(s.nombre LIKE %s OR s.rut LIKE %s)")
            params.extend([f"%{search_query}%", f"%{search_query}%"])
        
        if colegio_filtro:
            where_clauses.append("s.colegio_id = %s")
            params.append(colegio_filtro)

        where_sql = " WHERE " + " AND ".join(where_clauses) if where_clauses else ""

        # Contar total para paginación
        cursor.execute(f"SELECT COUNT(*) as total FROM students s {where_sql}", params)
        total_students = cursor.fetchone()['total']
        total_pages = (total_students + per_page - 1) // per_page

        # Obtener alumnos
        sql = f"""
            SELECT s.*, c.nombre as nombre_colegio 
            FROM students s
            JOIN colegios c ON s.colegio_id = c.id
            {where_sql}
            ORDER BY s.primer_apellido ASC
            LIMIT %s OFFSET %s
        """
        cursor.execute(sql, params + [per_page, offset])
        students = cursor.fetchall()

        # Lista de colegios para el filtro desplegable
        cursor.execute("SELECT id, nombre FROM colegios ORDER BY nombre")
        colegios = cursor.fetchall()

    except Exception as e:
        print(f"Error en admin_students: {e}")
        students, colegios, total_pages = [], [], 0
    finally:
        db.close()
    
    return render_template('admin/gestion_estudiantes.html', 
                           students=students, 
                           colegios=colegios,
                           search_query=search_query,
                           colegio_filtro=colegio_filtro,
                           page=page,
                           total_pages=total_pages)


# ======= CARGA MASIVA ESTUDIANTES ==================================================================

@app.route('/admin/students/upload', methods=['POST'])
def upload_students():
    colegio_id = request.form.get('colegio_id')
    file = request.files.get('archivo')
    
    if not file or not colegio_id:
        flash("Datos insuficientes para la carga", "warning")
        return redirect(url_for('admin_students'))

    try:
        df = pd.read_excel(file)
        # Normalizamos nombres de columnas para evitar errores de mayúsculas/espacios
        df.columns = [c.lower().strip() for c in df.columns]
        
        db = conectar_bd()
        cursor = db.cursor(dictionary=True)
        
        for _, row in df.iterrows():
            # 1. GESTIÓN DE CURSO
            nombre_curso = str(row['curso']).strip()
            cursor.execute("SELECT id FROM cursos WHERE nombre = %s AND colegio_id = %s", 
                         (nombre_curso, colegio_id))
            res_curso = cursor.fetchone()
            
            if res_curso:
                curso_id = res_curso['id']
            else:
                cursor.execute("INSERT INTO cursos (nombre, colegio_id) VALUES (%s, %s)", 
                             (nombre_curso, colegio_id))
                curso_id = cursor.lastrowid

            # 2. GESTIÓN DE ESTUDIANTE (Tabla 'students')
            # Usamos ON DUPLICATE KEY UPDATE para no fallar si el RUT ya existe
            sql_st = """
                INSERT INTO students 
                (colegio_id, curso_id, nombre, primer_apellido, segundo_apellido, rut, activo) 
                VALUES (%s, %s, %s, %s, %s, %s, 1)
                ON DUPLICATE KEY UPDATE 
                curso_id = VALUES(curso_id), 
                colegio_id = VALUES(colegio_id),
                nombre = VALUES(nombre)
            """
            cursor.execute(sql_st, (
                colegio_id, 
                curso_id, 
                str(row['nombre']).strip(), 
                str(row['primer_apellido']).strip(), 
                str(row['segundo_apellido']).strip(), 
                str(row['rut']).strip()
            ))
            
        db.commit()
        db.close()
        flash("Base de datos de estudiantes actualizada con éxito", "success")
    except Exception as e:
        flash(f"Error en el proceso: {str(e)}", "danger")
        
    return redirect(url_for('admin_students'))


# ======= BUSCAR ALUMNOS ============================================
@app.route('/admin/api/buscar-alumnos')
def api_buscar_alumnos():
    query = request.args.get('q', '')
    db = conectar_bd()
    cursor = db.cursor(dictionary=True)
    
    # Buscamos por nombre, apellido o RUT en tu tabla students
    sql = """
        SELECT s.id, s.nombre, s.primer_apellido, s.segundo_apellido, s.rut, c.nombre as curso_nombre
        FROM students s
        LEFT JOIN cursos c ON s.curso_id = c.id
        WHERE s.nombre LIKE %s OR s.primer_apellido LIKE %s OR s.rut LIKE %s
        LIMIT 10
    """
    like_query = f"%{query}%"
    cursor.execute(sql, (like_query, like_query, like_query))
    alumnos = cursor.fetchall()
    db.close()
    return jsonify(alumnos)


# ======= VINCULAR CENTRO FAMILIAR ============================================
@app.route('/admin/usuarios/vincular-familia', methods=['POST'])
def vincular_familia():
    user_id = request.form.get('user_id')
    student_id = request.form.get('student_id')
    
    try:
        db = conectar_bd()
        cursor = db.cursor(dictionary=True)
        
        # 1. Obtener datos del alumno para saber su curso y colegio
        cursor.execute("SELECT curso_id, colegio_id FROM students WHERE id = %s", (student_id,))
        info = cursor.fetchone()
        
        if info:
            # Vínculo directo Alumno-Apoderado
            cursor.execute("INSERT IGNORE INTO alumno_apoderado (alumno_id, apoderado_id) VALUES (%s, %s)", 
                         (student_id, user_id))
            
            # Acceso del Usuario al Colegio
            cursor.execute("INSERT IGNORE INTO user_colegio (user_id, colegio_id) VALUES (%s, %s)", 
                         (user_id, info['colegio_id']))
            
            # Acceso del Usuario al Curso
            cursor.execute("INSERT IGNORE INTO user_curso (user_id, curso_id) VALUES (%s, %s)", 
                         (user_id, info['curso_id']))
            
            db.commit()
            flash("Vínculos de acceso creados correctamente", "success")
            
        db.close()
    except Exception as e:
        flash(f"Error de base de datos: {e}", "danger")
    
    return redirect(url_for('admin_usuarios'))

# ======= RUTA PARA GESTIÓN DE EMPRESAS (BIZ) ============================================
@app.route('/admin/empresas')
def admin_empresas():
    db = conectar_bd()
    cursor = db.cursor(dictionary=True)
    
    try:
        # Consulta LIMPIA a la tabla 'empresas'
        # Aquí es donde usamos los likes y visualizaciones que creamos antes
        query = """
            SELECT id, nombre, logo_empresa, direccion, phone, estado
            FROM empresas
            ORDER BY nombre ASC
        """
        cursor.execute(query)
        empresas_data = cursor.fetchall()
    except Exception as e:
        print(f"Error en Empresas: {e}")
        empresas_data = []
    finally:
        db.close()
    
    return render_template('admin/gestion_empresas.html', empresas=empresas_data)

# ======= CREAR COLEGIOS ==================================================================

@app.route('/admin/colegios/crear', methods=['POST'])
def admin_crear_colegio():
    # Recibimos datos del formulario
    nombre = request.form.get('nombre')
    email = request.form.get('email')
    comuna = request.form.get('comuna')
    
    # Datos por defecto para una nueva institución
    password_inicial = "Apolink2026" 
    estado_inicial = "activo"

    db = conectar_bd()
    cursor = db.cursor()

    try:
        # Insertamos en la tabla empresas (que usas como colegios)
        sql = """
            INSERT INTO empresas (nombre_empresa, email, password, comuna, estado) 
            VALUES (%s, %s, %s, %s, %s)
        """
        cursor.execute(sql, (nombre, email, password_inicial, comuna, estado_inicial))
        db.commit()
        flash(f"Institución '{nombre}' creada con éxito", "success")
    except Exception as e:
        db.rollback()
        print(f"Error al crear colegio: {e}")
        flash("Hubo un error al crear la institución", "danger")
    finally:
        db.close()

    return redirect(url_for('admin_colegios'))



# ======= AUDITORIAS ==================================================================
def registrar_auditoria(usuario_id, accion, modulo, detalle):
    db = conectar_bd()
    cursor = db.cursor()
    # Usamos la estructura de tu tabla auditoria
    sql = "INSERT INTO auditoria (usuario_id, accion, modulo, detalle, fecha) VALUES (%s, %s, %s, %s, NOW())"
    cursor.execute(sql, (usuario_id, accion, modulo, detalle))
    db.commit()
    db.close()












# --- LOGOUT ------------------------------------------------------------------------------------------------------------------------------
@app.route('/logout')
def logout():
    session.clear()
    return redirect(url_for('index'))

if __name__ == '__main__':
    app.run(debug=True)