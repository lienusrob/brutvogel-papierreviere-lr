# -*- coding: utf-8 -*-
import os
from qgis.PyQt.QtCore import QCoreApplication, QDate, QDateTime, QVariant
from qgis.PyQt.QtGui import QIcon
from qgis.core import (QgsProcessing, QgsFeature, QgsGeometry, QgsFields, QgsField,
                       QgsProcessingAlgorithm, QgsCoordinateReferenceSystem,
                       QgsCoordinateTransform, QgsProcessingParameterFeatureSource,
                       QgsProcessingParameterDistance, QgsProcessingParameterNumber,
                       QgsProcessingParameterField, QgsProcessingParameterFeatureSink,
                       QgsWkbTypes, QgsSpatialIndex, QgsRectangle)
import math
import re

_PLUGIN_DIR = os.path.dirname(__file__)
_QSTR = QVariant.String
_QINT = QVariant.Int


class BrutvoegelAlgorithm(QgsProcessingAlgorithm):
    def tr(self, string):
        return QCoreApplication.translate('Processing', string)

    def createInstance(self):
        return BrutvoegelAlgorithm()

    def name(self):
        return 'brutvoegel_papierrevier_lr'

    def displayName(self):
        return self.tr('Brutvögel Papierreviere LR')

    def group(self):
        return self.tr('Brutvogel Werkzeuge')

    def groupId(self):
        return 'brutvoegel_papierrevier_lr'

    def icon(self):
        return QIcon(os.path.join(_PLUGIN_DIR, 'icon.svg'))

    def shortHelpString(self):
        return self.tr("""
<h3>Anleitung: Brutvogel Papierreviere</h3>
<p>Dieses Werkzeug erstellt automatisiert Revierpolygone für die avifaunistische Kartierung nach fachlichen Standards.</p>

<h4>Funktionsweise:</h4>
<ul>
    <li><b>Metrische Präzision (UTM 32N):</b> Alle Punkte werden intern in UTM 32N transformiert. Die Abstände sind also immer echte Meter.</li>
    <li><b>Clustering (50m):</b> Punkte werden zusammengefasst, wenn sie näher als die Suchdistanz (Standard 50m) zueinander liegen.</li>
    <li><b>Anti-Ketten-Regel (Dynamisch):</b> Um langgezogene Polygone zu verhindern, wird die Ausdehnung begrenzt. Der Faktor bezieht sich auf die Suchdistanz.</li>
    <li><b>Brutnachweise (BN):</b> Punkte mit Hinweisen wie "Nest", "Fütter", "Brüt" werden priorisiert.</li>
    <li><b>Geometrie:</b> Konvexe Hülle mit exaktem <b>1,5m Puffer</b>.</li>
    <li><b>Daten:</b> Alle Original-Attribute werden bewahrt.</li>
</ul>

<h4>Wichtige Parameter erklärt:</h4>
<ul>
    <li><b>Suchdistanz:</b> Der Radius, in dem nach Nachbarpunkten gesucht wird (Standard: 50m).</li>
    <li><b>Anti-Ketten-Faktor:</b> Begrenzt den maximalen Durchmesser eines Clusters relativ zum Startpunkt.<br><b>Empfehlung:</b> 1.2 (kompakt) bis 1.5 (toleranter).<br>Beispiel: Bei 50m Suchdistanz und Faktor 1.2 darf kein Punkt weiter als 60m vom ersten Punkt entfernt sein.</li>
    <li><b>Split-Schwellenwert:</b> Ab wie vielen Punkten soll ein Cluster geteilt werden? (Standard: 4).</li>
    <li><b>Verhaltens-Felder:</b> Optional – Felder mit Verhaltenstexten für Südbeck-Statuszuweisung (C16 bis A1).</li>
</ul>
""")

    def initAlgorithm(self, config=None):
        self.addParameter(QgsProcessingParameterFeatureSource(
            'INPUT', self.tr('Eingabe Punkte'), [QgsProcessing.TypeVectorPoint]))
        # parentParameterName='INPUT' sorgt für korrekte Einheitenanzeige (Meter)
        self.addParameter(QgsProcessingParameterDistance(
            'DISTANCE', self.tr('Suchdistanz (m)'),
            defaultValue=50.0, parentParameterName='INPUT'))
        self.addParameter(QgsProcessingParameterNumber(
            'CHAIN_FACTOR', self.tr('Anti-Ketten-Faktor'),
            type=QgsProcessingParameterNumber.Double,
            defaultValue=1.2, minValue=1.0, maxValue=5.0))
        self.addParameter(QgsProcessingParameterNumber(
            'MIN_POINTS', self.tr('Mindestanzahl Beob.'), defaultValue=2))
        self.addParameter(QgsProcessingParameterNumber(
            'SPLIT_THRESHOLD', self.tr('Split-Schwellenwert'), defaultValue=4))
        self.addParameter(QgsProcessingParameterField(
            'FIELD_DATE', self.tr('Datums-Feld'),
            parentLayerParameterName='INPUT', optional=True))
        self.addParameter(QgsProcessingParameterNumber(
            'MIN_DAYS', self.tr('Mindest-Tage (Phänologie)'), defaultValue=10))
        self.addParameter(QgsProcessingParameterField(
            'FIELD_ART', self.tr('Art-Name Feld'), parentLayerParameterName='INPUT'))
        # optional=True: Verhaltensfelder sind nicht zwingend erforderlich
        self.addParameter(QgsProcessingParameterField(
            'FIELDS_BEHAVIOR', self.tr('Verhaltens-Felder'),
            parentLayerParameterName='INPUT', allowMultiple=True, optional=True))
        self.addParameter(QgsProcessingParameterFeatureSink(
            'OUTPUT_POLY', self.tr('Reviere (Polygone)')))
        self.addParameter(QgsProcessingParameterFeatureSink(
            'OUTPUT_POINT', self.tr('Zentren')))

    def split_cluster(self, features, num_clusters):
        if len(features) < num_clusters:
            return [features]
        sorted_features = sorted(features, key=lambda f: f['pt'].x())
        splits = []
        chunk_size = math.ceil(len(sorted_features) / num_clusters)
        for i in range(0, len(sorted_features), chunk_size):
            chunk = sorted_features[i:i + chunk_size]
            if chunk:
                splits.append(chunk)
        return splits

    def parse_date(self, val):
        if isinstance(val, QDate):
            return val
        if isinstance(val, QDateTime):
            return val.date()
        s = str(val).strip()
        for fmt in ["yyyy-MM-dd", "dd.MM.yyyy", "dd.MM.yy"]:
            d = QDate.fromString(s[:10], fmt)
            if d.isValid():
                return d
        return None

    def processAlgorithm(self, parameters, context, feedback):
        source = self.parameterAsSource(parameters, 'INPUT', context)
        if source is None:
            feedback.reportError(self.tr('Keine gültige Eingabequelle.'))
            return {}

        feat_count = source.featureCount()
        if feat_count == 0:
            feedback.pushWarning(self.tr('Eingabe-Layer enthält keine Features.'))
            return {'OUTPUT_POLY': None, 'OUTPUT_POINT': None}

        dist_t   = self.parameterAsDouble(parameters, 'DISTANCE', context)
        chain_f  = self.parameterAsDouble(parameters, 'CHAIN_FACTOR', context)
        min_p    = self.parameterAsInt(parameters, 'MIN_POINTS', context)
        split_l  = self.parameterAsInt(parameters, 'SPLIT_THRESHOLD', context)
        date_f   = self.parameterAsString(parameters, 'FIELD_DATE', context)
        min_d    = self.parameterAsInt(parameters, 'MIN_DAYS', context)
        art_f    = self.parameterAsString(parameters, 'FIELD_ART', context)
        beh_fs   = self.parameterAsFields(parameters, 'FIELDS_BEHAVIOR', context) or []
        max_spread = dist_t * chain_f

        source_crs = source.sourceCrs()
        metric_crs = QgsCoordinateReferenceSystem('EPSG:25832')
        to_m = QgsCoordinateTransform(source_crs, metric_crs, context.transformContext())
        to_s = QgsCoordinateTransform(metric_crs, source_crs, context.transformContext())

        MAPPING = [
            (16, "C16 - Nest mit Jungen/Fütterung",   r"(\bfütter|\bjungv|\bfamili)"),
            (15, "C15 - Nest mit Eiern/brütend",       r"(\bbrüt|\bei\b|\beier\b|\bgelege)"),
            (14, "C14 - Kot/Futter tragend",           r"(\bgetragen|\bkotballen|\bfuttertrag)"),
            (10, "B10 - Nestbau/Nistmaterial",         r"(\bnestbau|\bhöhlenbau|\bbau\b)"),
            (4,  "B4 - Dauerhafte Anwesenheit",        r"(\bstationär|\bdauerhaft)"),
            (3,  "A3 - Gesang/Instrumentallaute",      r"(\bsing|\bgesang|\bruf\b|\btrommel)"),
            (1,  "A1 - Beobachtung zur Brutzeit",      r"(\bsichtung|\bbeobachtet)"),
        ]

        feedback.pushInfo(self.tr(f'Lade {feat_count} Features...'))
        art_groups = {}
        for i, feat in enumerate(source.getFeatures()):
            if feedback.isCanceled():
                return {}
            art = str(feat[art_f]).strip().upper()
            g = QgsGeometry(feat.geometry())
            if g.isNull():
                continue
            g.transform(to_m)
            pt = g.asPoint()
            dt = self.parse_date(feat[date_f]) if date_f else None
            bp, bs = 1, "A1"
            if beh_fs:
                txt = " ".join(str(feat[f]) for f in beh_fs if feat[f]).lower()
                for prio, s_txt, pat in MAPPING:
                    if re.search(pat, txt):
                        bp, bs = prio, s_txt
                        break
            art_groups.setdefault(art, []).append(
                {'f': feat, 'pt': pt, 'd': dt, 'is_c': bp >= 11, 'prio': bp, 'st': bs})
            feedback.setProgress(int(20 * i / feat_count))

        out_fields = QgsFields()
        for f in source.fields():
            out_fields.append(QgsField(f.name(), _QSTR, len=2500))
        out_fields.append(QgsField('Status',      _QSTR, len=100))
        out_fields.append(QgsField('Beob_Anz',    _QINT))
        out_fields.append(QgsField('Tage_Spanne', _QINT))

        (sink_poly, d_poly) = self.parameterAsSink(
            parameters, 'OUTPUT_POLY', context, out_fields, QgsWkbTypes.MultiPolygon, source_crs)
        (sink_pnt, d_pnt) = self.parameterAsSink(
            parameters, 'OUTPUT_POINT', context, out_fields, QgsWkbTypes.Point, source_crs)

        art_list = list(art_groups.items())
        for art_idx, (art, feats) in enumerate(art_list):
            if feedback.isCanceled():
                return {}
            feedback.pushInfo(self.tr(f'Clustere Art: {art} ({len(feats)} Punkte)'))

            # Spatial index für O(n log n) Nachbarsuche
            idx = QgsSpatialIndex()
            for i, p in enumerate(feats):
                sf = QgsFeature()
                sf.setId(i)
                sf.setGeometry(QgsGeometry.fromPointXY(p['pt']))
                idx.insertFeature(sf)

            used = set()
            for seed in feats:
                if seed['f'].id() in used:
                    continue

                cluster = [seed]
                used.add(seed['f'].id())
                stack   = [seed]
                seed_pt = seed['pt']

                while stack:
                    curr = stack.pop()
                    cp = curr['pt']
                    bb = QgsRectangle(cp.x() - dist_t, cp.y() - dist_t,
                                      cp.x() + dist_t, cp.y() + dist_t)
                    for ci in idx.intersects(bb):
                        cand = feats[ci]
                        if cand['f'].id() not in used:
                            d_n = math.sqrt(cp.sqrDist(cand['pt']))
                            d_c = math.sqrt(seed_pt.sqrDist(cand['pt']))
                            if d_n <= dist_t and d_c <= max_spread:
                                cluster.append(cand)
                                used.add(cand['f'].id())
                                stack.append(cand)

                span = 0
                if date_f:
                    ds = [x['d'] for x in cluster if x['d']]
                    if len(ds) >= 2:
                        span = min(ds).daysTo(max(ds))

                if len(cluster) < min_p and span < min_d and not any(x['is_c'] for x in cluster):
                    continue

                best = max(cluster, key=lambda x: x['prio'])
                final_st = best['st']
                if span >= min_d and best['prio'] < 4:
                    final_st = "B4 - Dauerhafte Anwesenheit (Zeit-Check)"

                s_count = (3 if len(cluster) >= split_l * 1.5 else
                           2 if len(cluster) >= split_l else 1)
                sub_clusters = self.split_cluster(cluster, s_count)

                for sub in sub_clusters:
                    if not sub:
                        continue
                    attr = [
                        ", ".join(set(str(x['f'][f.name()]) for x in sub if x['f'][f.name()]))
                        for f in source.fields()
                    ]
                    attr.extend([final_st, len(sub), span])

                    m_pts = QgsGeometry.fromMultiPointXY([x['pt'] for x in sub])
                    if m_pts.isNull():
                        continue
                    poly_geom = (m_pts.convexHull().buffer(1.5, 5)
                                 if len(sub) > 1 else m_pts.buffer(1.5, 5))
                    poly_geom.transform(to_s)

                    fp = QgsFeature(out_fields)
                    fp.setAttributes(attr)
                    fp.setGeometry(poly_geom)
                    sink_poly.addFeature(fp)

                    fpt = QgsFeature(out_fields)
                    fpt.setAttributes(attr)
                    fpt.setGeometry(poly_geom.centroid())
                    sink_pnt.addFeature(fpt)

            feedback.setProgress(20 + int(80 * (art_idx + 1) / len(art_list)))

        return {'OUTPUT_POLY': d_poly, 'OUTPUT_POINT': d_pnt}
