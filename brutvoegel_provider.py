# -*- coding: utf-8 -*-
import os
from qgis.core import QgsProcessingProvider, QgsApplication
from .brutvoegel_algorithm import BrutvoegelAlgorithm
from qgis.PyQt.QtGui import QIcon

PLUGIN_DIR = os.path.dirname(__file__)


class BrutvoegelProvider(QgsProcessingProvider):
    def __init__(self):
        QgsProcessingProvider.__init__(self)

    def loadAlgorithms(self):
        self.addAlgorithm(BrutvoegelAlgorithm())

    def id(self):
        return 'brutvoegel_papierrevier_lr'

    def name(self):
        return 'Brutvögel Papierreviere LR V2'

    def icon(self):
        return QIcon(os.path.join(PLUGIN_DIR, 'icon.svg'))


class BrutvoegelPlugin:
    def __init__(self, iface):
        self.iface = iface
        self.provider = None

    def initGui(self):
        self.provider = BrutvoegelProvider()
        QgsApplication.processingRegistry().addProvider(self.provider)

    def unload(self):
        if self.provider:
            QgsApplication.processingRegistry().removeProvider(self.provider)
