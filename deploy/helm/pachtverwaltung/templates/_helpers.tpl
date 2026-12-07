{{- define "pacht.name" -}}
{{- .Release.Name | trunc 40 | trimSuffix "-" -}}
{{- end -}}

{{- define "pacht.labels" -}}
app.kubernetes.io/name: pachtverwaltung
app.kubernetes.io/instance: {{ .Release.Name }}
app.kubernetes.io/version: {{ .Chart.AppVersion | quote }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
helm.sh/chart: {{ printf "%s-%s" .Chart.Name .Chart.Version }}
{{- end -}}

{{/* Auswahl-Labels einer Komponente: include "pacht.auswahl" (list . "api") */}}
{{- define "pacht.auswahl" -}}
app.kubernetes.io/name: pachtverwaltung
app.kubernetes.io/instance: {{ (index . 0).Release.Name }}
app.kubernetes.io/component: {{ index . 1 }}
{{- end -}}

{{- define "pacht.image" -}}
{{- $i := index . 0 -}}{{- $standard := index . 1 -}}
{{- if $i.digest -}}{{ $i.repository }}@{{ $i.digest }}{{- else -}}{{ $i.repository }}:{{ $i.tag | default $standard }}{{- end -}}
{{- end -}}

{{- define "pacht.tls" -}}
{{- has .Values.datenbank.sslmode (list "verify-ca" "verify-full") -}}
{{- end -}}

{{/* PodSecurity „restricted“: Pod-Ebene */}}
{{- define "pacht.podSicherheit" -}}
runAsNonRoot: true
runAsUser: {{ . }}
runAsGroup: {{ . }}
fsGroup: {{ . }}
seccompProfile: { type: RuntimeDefault }
{{- end -}}

{{/* PodSecurity „restricted“: Container-Ebene */}}
{{- define "pacht.containerSicherheit" -}}
allowPrivilegeEscalation: false
readOnlyRootFilesystem: true
capabilities: { drop: [ALL] }
{{- end -}}

{{/* Umgebung für API, Worker und Einrichtung: Verbindungen, Geheimnisse als Dateien unter /run/secrets */}}
{{- define "pacht.umgebung" -}}
{{- $d := .Values.datenbank -}}
{{- $dsn := printf "host=%s port=%v dbname=%s user=%s" $d.host $d.port $d.steuerDb $d.appBenutzer -}}
{{- if $d.sslmode }}{{ $dsn = printf "%s sslmode=%s" $dsn $d.sslmode }}{{ end -}}
{{- if eq (include "pacht.tls" .) "true" }}{{ $dsn = printf "%s sslrootcert=/run/secrets/db_ca.pem" $dsn }}{{ end }}
- { name: PACHT_UMGEBUNG, value: betrieb }
- { name: PACHT_STEUER_DSN, value: {{ $dsn | quote }} }
{{- if $d.sslmode }}
- { name: PACHT_DB_SSLMODE, value: {{ $d.sslmode | quote }} }
{{- end }}
{{- if eq (include "pacht.tls" .) "true" }}
- { name: PACHT_DB_SSLROOTCERT, value: /run/secrets/db_ca.pem }
{{- end }}
- { name: PACHT_APP_DB_USER, value: {{ $d.appBenutzer | quote }} }
- { name: PACHT_APP_DB_PASSWORT_FILE, value: /run/secrets/app_db_passwort }
- { name: PACHT_MANDANTEN_SCHLUESSEL_FILE, value: /run/secrets/mandanten_schluessel }
- { name: PACHT_PROTOKOLL_FORMAT, value: json }
{{- range $k, $v := .Values.umgebung }}
- { name: {{ $k }}, value: {{ $v | quote }} }
{{- end }}
{{- end -}}

{{- define "pacht.laufzeitSchluessel" -}}
{{- $s := list "app_db_passwort" "mandanten_schluessel" -}}
{{- if eq (include "pacht.tls" .) "true" }}{{- $s = append $s "db_ca.pem" -}}{{- end -}}
{{- toJson $s -}}
{{- end -}}
