{{/* Nom complet des objets : le nom de la release, ou release-chart s'ils diffèrent */}}
{{- define "restaurant-api.fullname" -}}
{{- if contains .Chart.Name .Release.Name -}}
{{- .Release.Name | trunc 63 | trimSuffix "-" -}}
{{- else -}}
{{- printf "%s-%s" .Release.Name .Chart.Name | trunc 63 | trimSuffix "-" -}}
{{- end -}}
{{- end -}}

{{/* Étiquettes qui sélectionnent les pods : ne doivent jamais changer entre deux versions */}}
{{- define "restaurant-api.selectorLabels" -}}
app.kubernetes.io/name: {{ .Chart.Name }}
app.kubernetes.io/instance: {{ .Release.Name }}
{{- end -}}

{{/* Étiquettes communes, avec la version déployée */}}
{{- define "restaurant-api.labels" -}}
{{ include "restaurant-api.selectorLabels" . }}
app.kubernetes.io/version: {{ include "restaurant-api.tag" . | trunc 63 | quote }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
helm.sh/chart: {{ printf "%s-%s" .Chart.Name .Chart.Version }}
{{- end -}}

{{/* Tag de l'image : refuse « latest » pour garder chaque déploiement traçable jusqu'à son commit */}}
{{- define "restaurant-api.tag" -}}
{{- $tag := default .Chart.AppVersion .Values.image.tag -}}
{{- if eq $tag "latest" -}}
{{- fail "image.tag=latest est interdit : utilisez le SHA du commit" -}}
{{- end -}}
{{- $tag -}}
{{- end -}}
