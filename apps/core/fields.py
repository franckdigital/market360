from rest_framework import serializers


class NomField(serializers.Field):
    """
    Libellé lisible d'une relation (str(obj)) en lecture seule.
    Remplace `CharField(source='relation.__str__')`, qui renvoie « <method-wrapper '__str__' of NoneType> »
    quand la relation est vide : ici on renvoie `default` (None par défaut).
    """

    def __init__(self, source, default=None, **kwargs):
        self.vide = default
        super().__init__(source=source, read_only=True, **kwargs)

    def get_attribute(self, instance):
        try:
            valeur = super().get_attribute(instance)
        except (AttributeError, KeyError):
            valeur = None
        return self.vide if valeur is None else valeur

    def to_representation(self, value):
        return str(value) if value is not None else self.vide
