--
-- PostgreSQL database dump
--

-- Dumped from database version 15.20
-- Dumped by pg_dump version 15.2

SET statement_timeout = 0;
SET lock_timeout = 0;
SET idle_in_transaction_session_timeout = 0;
SET client_encoding = 'UTF8';
SET standard_conforming_strings = on;
SELECT pg_catalog.set_config('search_path', '', false);
SET check_function_bodies = false;
SET xmloption = content;
SET client_min_messages = warning;
SET row_security = off;

--
-- Name: apogee_drp; Type: SCHEMA; Schema: -; Owner: -
--

CREATE SCHEMA apogee_drp;


SET default_tablespace = '';

SET default_table_access_method = heap;

--
-- Name: calib_status; Type: TABLE; Schema: apogee_drp; Owner: -
--

CREATE TABLE apogee_drp.calib_status (
    pk integer NOT NULL,
    logfile text,
    apred_vers text,
    v_apred text,
    instrument text,
    telescope text,
    mjd integer,
    caltype text,
    plate integer,
    configid text,
    designid text,
    fieldid text,
    pbskey text,
    checktime timestamp without time zone,
    num text,
    calfile text,
    success3d boolean,
    success2d boolean,
    success boolean,
    created timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: calib_status_pk_seq; Type: SEQUENCE; Schema: apogee_drp; Owner: -
--

CREATE SEQUENCE apogee_drp.calib_status_pk_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: calib_status_pk_seq; Type: SEQUENCE OWNED BY; Schema: apogee_drp; Owner: -
--

ALTER SEQUENCE apogee_drp.calib_status_pk_seq OWNED BY apogee_drp.calib_status.pk;


--
-- Name: daily_status; Type: TABLE; Schema: apogee_drp; Owner: -
--

CREATE TABLE apogee_drp.daily_status (
    pk integer NOT NULL,
    mjd integer,
    telescope text,
    nexposures text,
    nplanfiles text,
    begtime text,
    endtime text,
    success boolean,
    created timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: daily_status_pk_seq; Type: SEQUENCE; Schema: apogee_drp; Owner: -
--

CREATE SEQUENCE apogee_drp.daily_status_pk_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: daily_status_pk_seq; Type: SEQUENCE OWNED BY; Schema: apogee_drp; Owner: -
--

ALTER SEQUENCE apogee_drp.daily_status_pk_seq OWNED BY apogee_drp.daily_status.pk;


--
-- Name: exposure; Type: TABLE; Schema: apogee_drp; Owner: -
--

CREATE TABLE apogee_drp.exposure (
    pk integer NOT NULL,
    num integer,
    nread integer,
    exptype text,
    plateid text,
    exptime real,
    dateobs text,
    mjd integer,
    observatory text,
    created timestamp with time zone DEFAULT now() NOT NULL,
    arctype text,
    configid text,
    designid text,
    fieldid text,
    dithpix real,
    gangstate text,
    shutter text,
    calshutter text
);


--
-- Name: exposure_pk_seq; Type: SEQUENCE; Schema: apogee_drp; Owner: -
--

CREATE SEQUENCE apogee_drp.exposure_pk_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: exposure_pk_seq; Type: SEQUENCE OWNED BY; Schema: apogee_drp; Owner: -
--

ALTER SEQUENCE apogee_drp.exposure_pk_seq OWNED BY apogee_drp.exposure.pk;


--
-- Name: exposure_status; Type: TABLE; Schema: apogee_drp; Owner: -
--

CREATE TABLE apogee_drp.exposure_status (
    pk integer NOT NULL,
    exposure_pk text,
    planfile text,
    apred_vers text,
    instrument text,
    telescope text,
    platetype text,
    mjd integer,
    plate integer,
    proctype text,
    pbskey text,
    checktime timestamp without time zone,
    num integer,
    success boolean,
    created timestamp with time zone DEFAULT now() NOT NULL,
    v_apred text,
    configid text,
    designid text,
    fieldid text
);


--
-- Name: exposure_status_pk_seq; Type: SEQUENCE; Schema: apogee_drp; Owner: -
--

CREATE SEQUENCE apogee_drp.exposure_status_pk_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: exposure_status_pk_seq; Type: SEQUENCE OWNED BY; Schema: apogee_drp; Owner: -
--

ALTER SEQUENCE apogee_drp.exposure_status_pk_seq OWNED BY apogee_drp.exposure_status.pk;


--
-- Name: mastercal_status; Type: TABLE; Schema: apogee_drp; Owner: -
--

CREATE TABLE apogee_drp.mastercal_status (
    pk integer NOT NULL,
    logfile text,
    apred_vers text,
    v_apred text,
    instrument text,
    telescope text,
    caltype text,
    pbskey text,
    checktime timestamp without time zone,
    name text,
    calfile text,
    success boolean,
    created timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: mastercal_status_pk_seq; Type: SEQUENCE; Schema: apogee_drp; Owner: -
--

CREATE SEQUENCE apogee_drp.mastercal_status_pk_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: mastercal_status_pk_seq; Type: SEQUENCE OWNED BY; Schema: apogee_drp; Owner: -
--

ALTER SEQUENCE apogee_drp.mastercal_status_pk_seq OWNED BY apogee_drp.mastercal_status.pk;


--
-- Name: plan; Type: TABLE; Schema: apogee_drp; Owner: -
--

CREATE TABLE apogee_drp.plan (
    pk integer NOT NULL,
    planfile text,
    apred_vers text,
    telescope text,
    instrument text,
    mjd integer,
    plate integer,
    platetype text,
    created timestamp with time zone DEFAULT now() NOT NULL,
    v_apred text,
    configid text,
    designid text,
    fieldid text,
    fps boolean,
    pbskey text DEFAULT ''::text,
    success boolean
);


--
-- Name: plan_pk_seq; Type: SEQUENCE; Schema: apogee_drp; Owner: -
--

CREATE SEQUENCE apogee_drp.plan_pk_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: plan_pk_seq; Type: SEQUENCE OWNED BY; Schema: apogee_drp; Owner: -
--

ALTER SEQUENCE apogee_drp.plan_pk_seq OWNED BY apogee_drp.plan.pk;


--
-- Name: rv_status; Type: TABLE; Schema: apogee_drp; Owner: -
--

CREATE TABLE apogee_drp.rv_status (
    pk integer NOT NULL,
    apogee_id text,
    apred_vers text,
    telescope text,
    healpix integer,
    nvisits integer,
    pbskey text,
    file text,
    checktime timestamp without time zone,
    success boolean,
    created timestamp with time zone DEFAULT now() NOT NULL,
    v_apred text
);


--
-- Name: rv_status_pk_seq; Type: SEQUENCE; Schema: apogee_drp; Owner: -
--

CREATE SEQUENCE apogee_drp.rv_status_pk_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: rv_status_pk_seq; Type: SEQUENCE OWNED BY; Schema: apogee_drp; Owner: -
--

ALTER SEQUENCE apogee_drp.rv_status_pk_seq OWNED BY apogee_drp.rv_status.pk;


--
-- Name: rv_visit; Type: TABLE; Schema: apogee_drp; Owner: -
--

CREATE TABLE apogee_drp.rv_visit (
    pk integer NOT NULL,
    visit_pk integer,
    apogee_id text,
    catalogid bigint,
    star_pk integer,
    starver text,
    file text,
    uri text,
    fiberid smallint,
    plate text,
    mjd integer,
    telescope text,
    ra double precision,
    "dec" double precision,
    hmag real,
    snr real,
    dateobs text,
    jd double precision,
    bc real,
    vtype smallint,
    vrel real,
    vrelerr real,
    vrad real,
    chisq real,
    rv_teff real,
    rv_tefferr real,
    rv_feh real,
    rv_feherr real,
    rv_logg real,
    rv_loggerr real,
    xcorr_vrel real,
    xcorr_vrelerr real,
    xcorr_vrad real,
    n_components integer,
    rv_components real[],
    apred_vers text,
    created timestamp with time zone DEFAULT now() NOT NULL,
    v_apred text,
    goodvisit boolean DEFAULT false,
    rv_ccpfwhm real,
    rv_autofwhm real,
    visitflag integer DEFAULT 0,
    visitflags text DEFAULT ''::text
);


--
-- Name: rv_visit_pk_seq; Type: SEQUENCE; Schema: apogee_drp; Owner: -
--

CREATE SEQUENCE apogee_drp.rv_visit_pk_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: rv_visit_pk_seq; Type: SEQUENCE OWNED BY; Schema: apogee_drp; Owner: -
--

ALTER SEQUENCE apogee_drp.rv_visit_pk_seq OWNED BY apogee_drp.rv_visit.pk;


--
-- Name: star; Type: TABLE; Schema: apogee_drp; Owner: -
--

CREATE TABLE apogee_drp.star (
    pk integer NOT NULL,
    apogee_id text,
    file text,
    uri text,
    starver text,
    mjdbeg integer,
    mjdend integer,
    telescope text,
    apred_vers text,
    healpix integer,
    snr real,
    ra double precision,
    "dec" double precision,
    glon double precision,
    glat double precision,
    jmag real,
    jerr real,
    hmag real,
    herr real,
    kmag real,
    kerr real,
    src_h text,
    targ_pmra real,
    targ_pmdec real,
    targ_pm_src text,
    apogee_target1 integer,
    apogee_target2 integer,
    apogee2_target1 integer,
    apogee2_target2 integer,
    apogee2_target3 integer,
    apogee2_target4 integer,
    catalogid bigint,
    gaia_sourceid bigint,
    gaia_plx real,
    gaia_plx_error real,
    gaia_pmra real,
    gaia_pmra_error real,
    gaia_pmdec real,
    gaia_pmdec_error real,
    gaia_gmag real,
    gaia_gerr real,
    gaia_bpmag real,
    gaia_bperr real,
    gaia_rpmag real,
    gaia_rperr real,
    sdssv_apogee_target0 integer,
    firstcarton text,
    targflags text,
    nvisits integer,
    ngoodvisits integer,
    ngoodrvs integer,
    starflag integer,
    starflags text,
    andflag integer,
    andflags text,
    vrad real,
    vscatter real,
    verr real,
    vmederr real,
    chisq real,
    rv_teff real,
    rv_tefferr real,
    rv_logg real,
    rv_loggerr real,
    rv_feh real,
    rv_feherr real,
    rv_ccpfwhm real,
    rv_autofwhm real,
    n_components integer,
    meanfib real,
    sigfib real,
    nres text,
    created timestamp with time zone DEFAULT now() NOT NULL,
    v_apred text,
    cadence text,
    program text,
    category text,
    gaia_release text,
    sdss_id bigint,
    sdss5_target_carton_pks text,
    sdss5_target_cartons text,
    sdss5_target_flagshex text,
    ra_sdss_id double precision,
    dec_sdss_id double precision,
    sdss5_target_pks text,
    sdss5_target_catalogids text,
    brightneicount integer,
    brightneiflag integer,
    brightneifluxfrac real
);


--
-- Name: star_latest; Type: VIEW; Schema: apogee_drp; Owner: -
--

CREATE VIEW apogee_drp.star_latest AS
 SELECT star.pk,
    star.apogee_id,
    star.file,
    star.uri,
    star.starver,
    star.mjdbeg,
    star.mjdend,
    star.telescope,
    star.apred_vers,
    star.healpix,
    star.snr,
    star.ra,
    star."dec",
    star.glon,
    star.glat,
    star.jmag,
    star.jerr,
    star.hmag,
    star.herr,
    star.kmag,
    star.kerr,
    star.src_h,
    star.targ_pmra,
    star.targ_pmdec,
    star.targ_pm_src,
    star.apogee_target1,
    star.apogee_target2,
    star.apogee2_target1,
    star.apogee2_target2,
    star.apogee2_target3,
    star.apogee2_target4,
    star.catalogid,
    star.gaia_sourceid AS gaiadr2_sourceid,
    star.gaia_plx AS gaiadr2_plx,
    star.gaia_plx_error AS gaiadr2_plx_error,
    star.gaia_pmra AS gaiadr2_pmra,
    star.gaia_pmra_error AS gaiadr2_pmra_error,
    star.gaia_pmdec AS gaiadr2_pmdec,
    star.gaia_pmdec_error AS gaiadr2_pmdec_error,
    star.gaia_gmag AS gaiadr2_gmag,
    star.gaia_gerr AS gaiadr2_gerr,
    star.gaia_bpmag AS gaiadr2_bpmag,
    star.gaia_bperr AS gaiadr2_bperr,
    star.gaia_rpmag AS gaiadr2_rpmag,
    star.gaia_rperr AS gaiadr2_rperr,
    star.sdssv_apogee_target0,
    star.firstcarton,
    star.targflags,
    star.nvisits,
    star.ngoodvisits,
    star.ngoodrvs,
    star.starflag,
    star.starflags,
    star.andflag,
    star.andflags,
    star.vrad AS vheliobary,
    star.vscatter,
    star.verr,
    star.vmederr,
    star.chisq,
    star.rv_teff,
    star.rv_tefferr,
    star.rv_logg,
    star.rv_loggerr,
    star.rv_feh,
    star.rv_feherr,
    star.rv_ccpfwhm,
    star.rv_autofwhm,
    star.n_components,
    star.meanfib,
    star.sigfib,
    star.nres,
    star.created
   FROM apogee_drp.star
  WHERE ((star.apogee_id, star.apred_vers, star.telescope, star.starver) IN ( SELECT star_1.apogee_id,
            star_1.apred_vers,
            star_1.telescope,
            max(star_1.starver) AS max
           FROM apogee_drp.star star_1
          GROUP BY star_1.apogee_id, star_1.apred_vers, star_1.telescope));


--
-- Name: star_pk_seq; Type: SEQUENCE; Schema: apogee_drp; Owner: -
--

CREATE SEQUENCE apogee_drp.star_pk_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: star_pk_seq; Type: SEQUENCE OWNED BY; Schema: apogee_drp; Owner: -
--

ALTER SEQUENCE apogee_drp.star_pk_seq OWNED BY apogee_drp.star.pk;


--
-- Name: test; Type: TABLE; Schema: apogee_drp; Owner: -
--

CREATE TABLE apogee_drp.test (
    pk integer NOT NULL,
    id text,
    version text,
    telescope text,
    width text,
    flux real[]
);


--
-- Name: test_pk_seq; Type: SEQUENCE; Schema: apogee_drp; Owner: -
--

CREATE SEQUENCE apogee_drp.test_pk_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: test_pk_seq; Type: SEQUENCE OWNED BY; Schema: apogee_drp; Owner: -
--

ALTER SEQUENCE apogee_drp.test_pk_seq OWNED BY apogee_drp.test.pk;


--
-- Name: version; Type: TABLE; Schema: apogee_drp; Owner: -
--

CREATE TABLE apogee_drp.version (
    pk integer NOT NULL,
    name text,
    type text,
    current boolean,
    datarelease text,
    modified text,
    created timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: version_pk_seq; Type: SEQUENCE; Schema: apogee_drp; Owner: -
--

CREATE SEQUENCE apogee_drp.version_pk_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: version_pk_seq; Type: SEQUENCE OWNED BY; Schema: apogee_drp; Owner: -
--

ALTER SEQUENCE apogee_drp.version_pk_seq OWNED BY apogee_drp.version.pk;


--
-- Name: visit; Type: TABLE; Schema: apogee_drp; Owner: -
--

CREATE TABLE apogee_drp.visit (
    pk integer NOT NULL,
    apogee_id text,
    target_id text,
    file text,
    uri text,
    fiberid smallint,
    plate text,
    mjd integer,
    telescope text,
    apred_vers text,
    survey text,
    field text,
    programname text,
    objtype text,
    ra double precision,
    "dec" double precision,
    glon double precision,
    glat double precision,
    jmag real,
    jerr real,
    hmag real,
    herr real,
    kmag real,
    kerr real,
    src_h text,
    pmra real,
    pmdec real,
    pm_src text,
    apogee_target1 integer,
    apogee_target2 integer,
    apogee_target3 integer,
    apogee_target4 integer,
    catalogid bigint,
    gaia_sourceid bigint,
    gaia_plx real,
    gaia_plx_error real,
    gaia_pmra real,
    gaia_pmra_error real,
    gaia_pmdec real,
    gaia_pmdec_error real,
    gaia_gmag real,
    gaia_gerr real,
    gaia_bpmag real,
    gaia_bperr real,
    gaia_rpmag real,
    gaia_rperr real,
    sdssv_apogee_target0 integer,
    firstcarton text,
    targflags text,
    snr real,
    visitflag integer,
    visitflags text,
    dateobs text,
    jd double precision,
    created timestamp with time zone DEFAULT now() NOT NULL,
    v_apred text,
    assigned smallint,
    on_target smallint,
    valid smallint,
    cadence text,
    program text,
    category text,
    exptime real,
    nframes integer,
    gaia_release text,
    design text,
    sdss_id bigint,
    sdss5_target_carton_pks text,
    sdss5_target_cartons text,
    sdss5_target_flagshex text,
    ra_sdss_id double precision,
    dec_sdss_id double precision,
    healpix integer,
    sdss5_target_pks text,
    sdss5_target_catalogids text,
    brightneicount integer,
    brightneiflag integer,
    brightneifluxfrac real,
    too boolean,
    relflux real DEFAULT 'NaN'::real,
    mtpflux real DEFAULT 'NaN'::real,
    delta_ra double precision DEFAULT 'NaN'::real,
    delta_dec double precision DEFAULT 'NaN'::real
);


--
-- Name: visit_latest; Type: VIEW; Schema: apogee_drp; Owner: -
--

CREATE VIEW apogee_drp.visit_latest AS
 WITH rv AS (
         SELECT rr.pk,
            rr.visit_pk,
            rr.apogee_id,
            rr.catalogid,
            rr.star_pk,
            rr.starver,
            rr.file,
            rr.uri,
            rr.fiberid,
            rr.plate,
            rr.mjd,
            rr.telescope,
            rr.ra,
            rr."dec",
            rr.hmag,
            rr.snr,
            rr.dateobs,
            rr.jd,
            rr.bc,
            rr.vtype,
            rr.vrel,
            rr.vrelerr,
            rr.vrad,
            rr.chisq,
            rr.rv_teff,
            rr.rv_tefferr,
            rr.rv_feh,
            rr.rv_feherr,
            rr.rv_logg,
            rr.rv_loggerr,
            rr.xcorr_vrel,
            rr.xcorr_vrelerr,
            rr.xcorr_vrad,
            rr.n_components,
            rr.rv_components,
            rr.apred_vers,
            rr.created,
            rr.v_apred,
            rr.goodvisit
           FROM apogee_drp.rv_visit rr
          WHERE ((rr.apogee_id, rr.apred_vers, rr.telescope, rr.starver) IN ( SELECT rv_visit.apogee_id,
                    rv_visit.apred_vers,
                    rv_visit.telescope,
                    max(rv_visit.starver) AS max
                   FROM apogee_drp.rv_visit
                  GROUP BY rv_visit.apogee_id, rv_visit.apred_vers, rv_visit.telescope))
        )
 SELECT v.apogee_id,
    v.target_id,
    v.catalogid,
    v.sdss_id,
    v.apred_vers,
    v.v_apred,
    v.file,
    v.uri,
    v.fiberid,
    v.plate,
    v.exptime,
    v.nframes,
    v.mjd,
    v.telescope,
    v.survey,
    v.field,
    v.design,
    v.programname,
    v.too,
    v.ra,
    v."dec",
    v.glon,
    v.glat,
    v.jmag,
    v.jerr,
    v.hmag,
    v.herr,
    v.kmag,
    v.kerr,
    v.src_h,
    v.pmra,
    v.pmdec,
    v.pm_src,
    v.apogee_target1,
    v.apogee_target2,
    v.apogee_target3,
    v.apogee_target4,
    v.sdssv_apogee_target0,
    v.firstcarton,
    v.cadence,
    v.program,
    v.category,
    v.targflags,
    v.gaia_release,
    v.gaia_plx,
    v.gaia_plx_error,
    v.gaia_pmra,
    v.gaia_pmra_error,
    v.gaia_pmdec,
    v.gaia_pmdec_error,
    v.gaia_gmag,
    v.gaia_gerr,
    v.gaia_bpmag,
    v.gaia_bperr,
    v.gaia_rpmag,
    v.gaia_rperr,
    v.snr,
    v.visitflag AS starflag,
    v.visitflags AS starflags,
    v.dateobs,
    v.jd,
    rv.starver,
    rv.bc,
    rv.vtype,
    rv.vrel,
    rv.vrelerr,
    rv.vrad,
    rv.chisq,
    rv.rv_teff,
    rv.rv_feh,
    rv.rv_logg,
    rv.xcorr_vrel,
    rv.xcorr_vrelerr,
    rv.xcorr_vrad,
    rv.n_components,
    rv.rv_components,
    rv.goodvisit
   FROM (apogee_drp.visit v
     LEFT JOIN rv ON ((rv.visit_pk = v.pk)));


--
-- Name: visit_pk_seq; Type: SEQUENCE; Schema: apogee_drp; Owner: -
--

CREATE SEQUENCE apogee_drp.visit_pk_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: visit_pk_seq; Type: SEQUENCE OWNED BY; Schema: apogee_drp; Owner: -
--

ALTER SEQUENCE apogee_drp.visit_pk_seq OWNED BY apogee_drp.visit.pk;


--
-- Name: visit_status; Type: TABLE; Schema: apogee_drp; Owner: -
--

CREATE TABLE apogee_drp.visit_status (
    pk integer NOT NULL,
    planfile text,
    logfile text,
    errfile text,
    apred_vers text,
    instrument text,
    telescope text,
    platetype text,
    mjd integer,
    plate integer,
    nobj integer,
    pbskey text,
    checktime timestamp without time zone,
    ap3d_success boolean,
    ap3d_nexp_success integer,
    ap2d_success boolean,
    ap2d_nexp_success integer,
    apcframe_success boolean,
    apcframe_nexp_success integer,
    applate_success boolean,
    apvisit_success boolean,
    apvisit_nobj_success integer,
    apvisitsum_success boolean,
    success boolean,
    created timestamp with time zone DEFAULT now() NOT NULL,
    v_apred text,
    configid text,
    designid text,
    fieldid text
);


--
-- Name: visit_status_pk_seq; Type: SEQUENCE; Schema: apogee_drp; Owner: -
--

CREATE SEQUENCE apogee_drp.visit_status_pk_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: visit_status_pk_seq; Type: SEQUENCE OWNED BY; Schema: apogee_drp; Owner: -
--

ALTER SEQUENCE apogee_drp.visit_status_pk_seq OWNED BY apogee_drp.visit_status.pk;


--
-- Name: calib_status pk; Type: DEFAULT; Schema: apogee_drp; Owner: -
--

ALTER TABLE ONLY apogee_drp.calib_status ALTER COLUMN pk SET DEFAULT nextval('apogee_drp.calib_status_pk_seq'::regclass);


--
-- Name: daily_status pk; Type: DEFAULT; Schema: apogee_drp; Owner: -
--

ALTER TABLE ONLY apogee_drp.daily_status ALTER COLUMN pk SET DEFAULT nextval('apogee_drp.daily_status_pk_seq'::regclass);


--
-- Name: exposure pk; Type: DEFAULT; Schema: apogee_drp; Owner: -
--

ALTER TABLE ONLY apogee_drp.exposure ALTER COLUMN pk SET DEFAULT nextval('apogee_drp.exposure_pk_seq'::regclass);


--
-- Name: exposure_status pk; Type: DEFAULT; Schema: apogee_drp; Owner: -
--

ALTER TABLE ONLY apogee_drp.exposure_status ALTER COLUMN pk SET DEFAULT nextval('apogee_drp.exposure_status_pk_seq'::regclass);


--
-- Name: mastercal_status pk; Type: DEFAULT; Schema: apogee_drp; Owner: -
--

ALTER TABLE ONLY apogee_drp.mastercal_status ALTER COLUMN pk SET DEFAULT nextval('apogee_drp.mastercal_status_pk_seq'::regclass);


--
-- Name: plan pk; Type: DEFAULT; Schema: apogee_drp; Owner: -
--

ALTER TABLE ONLY apogee_drp.plan ALTER COLUMN pk SET DEFAULT nextval('apogee_drp.plan_pk_seq'::regclass);


--
-- Name: rv_status pk; Type: DEFAULT; Schema: apogee_drp; Owner: -
--

ALTER TABLE ONLY apogee_drp.rv_status ALTER COLUMN pk SET DEFAULT nextval('apogee_drp.rv_status_pk_seq'::regclass);


--
-- Name: rv_visit pk; Type: DEFAULT; Schema: apogee_drp; Owner: -
--

ALTER TABLE ONLY apogee_drp.rv_visit ALTER COLUMN pk SET DEFAULT nextval('apogee_drp.rv_visit_pk_seq'::regclass);


--
-- Name: star pk; Type: DEFAULT; Schema: apogee_drp; Owner: -
--

ALTER TABLE ONLY apogee_drp.star ALTER COLUMN pk SET DEFAULT nextval('apogee_drp.star_pk_seq'::regclass);


--
-- Name: test pk; Type: DEFAULT; Schema: apogee_drp; Owner: -
--

ALTER TABLE ONLY apogee_drp.test ALTER COLUMN pk SET DEFAULT nextval('apogee_drp.test_pk_seq'::regclass);


--
-- Name: version pk; Type: DEFAULT; Schema: apogee_drp; Owner: -
--

ALTER TABLE ONLY apogee_drp.version ALTER COLUMN pk SET DEFAULT nextval('apogee_drp.version_pk_seq'::regclass);


--
-- Name: visit pk; Type: DEFAULT; Schema: apogee_drp; Owner: -
--

ALTER TABLE ONLY apogee_drp.visit ALTER COLUMN pk SET DEFAULT nextval('apogee_drp.visit_pk_seq'::regclass);


--
-- Name: visit_status pk; Type: DEFAULT; Schema: apogee_drp; Owner: -
--

ALTER TABLE ONLY apogee_drp.visit_status ALTER COLUMN pk SET DEFAULT nextval('apogee_drp.visit_status_pk_seq'::regclass);


--
-- Name: calib_status calib_status_pkey; Type: CONSTRAINT; Schema: apogee_drp; Owner: -
--

ALTER TABLE ONLY apogee_drp.calib_status
    ADD CONSTRAINT calib_status_pkey PRIMARY KEY (pk);


--
-- Name: daily_status daily_status_pkey; Type: CONSTRAINT; Schema: apogee_drp; Owner: -
--

ALTER TABLE ONLY apogee_drp.daily_status
    ADD CONSTRAINT daily_status_pkey PRIMARY KEY (pk);


--
-- Name: exposure exposure_num_observatory_key; Type: CONSTRAINT; Schema: apogee_drp; Owner: -
--

ALTER TABLE ONLY apogee_drp.exposure
    ADD CONSTRAINT exposure_num_observatory_key UNIQUE (num, observatory);


--
-- Name: exposure exposure_pkey; Type: CONSTRAINT; Schema: apogee_drp; Owner: -
--

ALTER TABLE ONLY apogee_drp.exposure
    ADD CONSTRAINT exposure_pkey PRIMARY KEY (pk);


--
-- Name: exposure_status exposure_status_pkey; Type: CONSTRAINT; Schema: apogee_drp; Owner: -
--

ALTER TABLE ONLY apogee_drp.exposure_status
    ADD CONSTRAINT exposure_status_pkey PRIMARY KEY (pk);


--
-- Name: mastercal_status mastercal_status_pkey; Type: CONSTRAINT; Schema: apogee_drp; Owner: -
--

ALTER TABLE ONLY apogee_drp.mastercal_status
    ADD CONSTRAINT mastercal_status_pkey PRIMARY KEY (pk);


--
-- Name: plan plan_pkey; Type: CONSTRAINT; Schema: apogee_drp; Owner: -
--

ALTER TABLE ONLY apogee_drp.plan
    ADD CONSTRAINT plan_pkey PRIMARY KEY (pk);


--
-- Name: rv_status rv_status_pkey; Type: CONSTRAINT; Schema: apogee_drp; Owner: -
--

ALTER TABLE ONLY apogee_drp.rv_status
    ADD CONSTRAINT rv_status_pkey PRIMARY KEY (pk);


--
-- Name: rv_visit rv_visit_apred_vers_telescope_plate_mjd_fiberid_starver_key; Type: CONSTRAINT; Schema: apogee_drp; Owner: -
--

ALTER TABLE ONLY apogee_drp.rv_visit
    ADD CONSTRAINT rv_visit_apred_vers_telescope_plate_mjd_fiberid_starver_key UNIQUE (apred_vers, telescope, plate, mjd, fiberid, starver);


--
-- Name: rv_visit rv_visit_pkey; Type: CONSTRAINT; Schema: apogee_drp; Owner: -
--

ALTER TABLE ONLY apogee_drp.rv_visit
    ADD CONSTRAINT rv_visit_pkey PRIMARY KEY (pk);


--
-- Name: star star_apred_vers_telescope_apogee_id_starver_key; Type: CONSTRAINT; Schema: apogee_drp; Owner: -
--

ALTER TABLE ONLY apogee_drp.star
    ADD CONSTRAINT star_apred_vers_telescope_apogee_id_starver_key UNIQUE (apred_vers, telescope, apogee_id, starver);


--
-- Name: star star_pkey; Type: CONSTRAINT; Schema: apogee_drp; Owner: -
--

ALTER TABLE ONLY apogee_drp.star
    ADD CONSTRAINT star_pkey PRIMARY KEY (pk);


--
-- Name: test test_id_version_telescope_key; Type: CONSTRAINT; Schema: apogee_drp; Owner: -
--

ALTER TABLE ONLY apogee_drp.test
    ADD CONSTRAINT test_id_version_telescope_key UNIQUE (id, version, telescope);


--
-- Name: test test_pkey; Type: CONSTRAINT; Schema: apogee_drp; Owner: -
--

ALTER TABLE ONLY apogee_drp.test
    ADD CONSTRAINT test_pkey PRIMARY KEY (pk);


--
-- Name: version version_pkey; Type: CONSTRAINT; Schema: apogee_drp; Owner: -
--

ALTER TABLE ONLY apogee_drp.version
    ADD CONSTRAINT version_pkey PRIMARY KEY (pk);


--
-- Name: visit visit_apred_vers_telescope_plate_mjd_fiberid_key; Type: CONSTRAINT; Schema: apogee_drp; Owner: -
--

ALTER TABLE ONLY apogee_drp.visit
    ADD CONSTRAINT visit_apred_vers_telescope_plate_mjd_fiberid_key UNIQUE (apred_vers, telescope, plate, mjd, fiberid);


--
-- Name: visit visit_pkey; Type: CONSTRAINT; Schema: apogee_drp; Owner: -
--

ALTER TABLE ONLY apogee_drp.visit
    ADD CONSTRAINT visit_pkey PRIMARY KEY (pk);


--
-- Name: visit_status visit_status_pkey; Type: CONSTRAINT; Schema: apogee_drp; Owner: -
--

ALTER TABLE ONLY apogee_drp.visit_status
    ADD CONSTRAINT visit_status_pkey PRIMARY KEY (pk);


--
--




--
--




--
--




--
-- Name: apogee_id_pk; Type: INDEX; Schema: apogee_drp; Owner: -
--

CREATE INDEX apogee_id_pk ON apogee_drp.visit USING btree (apogee_id);


--
-- Name: calib_status_caltype_idx; Type: INDEX; Schema: apogee_drp; Owner: -
--

CREATE INDEX calib_status_caltype_idx ON apogee_drp.calib_status USING btree (caltype);


--
-- Name: calib_status_instrument_idx; Type: INDEX; Schema: apogee_drp; Owner: -
--

CREATE INDEX calib_status_instrument_idx ON apogee_drp.calib_status USING btree (instrument);


--
-- Name: calib_status_mjd_idx; Type: INDEX; Schema: apogee_drp; Owner: -
--

CREATE INDEX calib_status_mjd_idx ON apogee_drp.calib_status USING btree (mjd);


--
-- Name: calib_status_num_idx; Type: INDEX; Schema: apogee_drp; Owner: -
--

CREATE INDEX calib_status_num_idx ON apogee_drp.calib_status USING btree (num);


--
-- Name: calib_status_plate_idx; Type: INDEX; Schema: apogee_drp; Owner: -
--

CREATE INDEX calib_status_plate_idx ON apogee_drp.calib_status USING btree (plate);


--
-- Name: calib_status_telescope_idx; Type: INDEX; Schema: apogee_drp; Owner: -
--

CREATE INDEX calib_status_telescope_idx ON apogee_drp.calib_status USING btree (telescope);


--
-- Name: daily_status_begtime_idx; Type: INDEX; Schema: apogee_drp; Owner: -
--

CREATE INDEX daily_status_begtime_idx ON apogee_drp.daily_status USING btree (begtime);


--
-- Name: daily_status_endtime_idx; Type: INDEX; Schema: apogee_drp; Owner: -
--

CREATE INDEX daily_status_endtime_idx ON apogee_drp.daily_status USING btree (endtime);


--
-- Name: daily_status_mjd_idx; Type: INDEX; Schema: apogee_drp; Owner: -
--

CREATE INDEX daily_status_mjd_idx ON apogee_drp.daily_status USING btree (mjd);


--
-- Name: daily_status_telescope_idx; Type: INDEX; Schema: apogee_drp; Owner: -
--

CREATE INDEX daily_status_telescope_idx ON apogee_drp.daily_status USING btree (telescope);


--
-- Name: exposure_mjd_idx; Type: INDEX; Schema: apogee_drp; Owner: -
--

CREATE INDEX exposure_mjd_idx ON apogee_drp.exposure USING btree (mjd);


--
-- Name: exposure_num_idx; Type: INDEX; Schema: apogee_drp; Owner: -
--

CREATE INDEX exposure_num_idx ON apogee_drp.exposure USING btree (num);


--
-- Name: exposure_status_instrument_idx; Type: INDEX; Schema: apogee_drp; Owner: -
--

CREATE INDEX exposure_status_instrument_idx ON apogee_drp.exposure_status USING btree (instrument);


--
-- Name: exposure_status_mjd_idx; Type: INDEX; Schema: apogee_drp; Owner: -
--

CREATE INDEX exposure_status_mjd_idx ON apogee_drp.exposure_status USING btree (mjd);


--
-- Name: exposure_status_num_idx; Type: INDEX; Schema: apogee_drp; Owner: -
--

CREATE INDEX exposure_status_num_idx ON apogee_drp.exposure_status USING btree (num);


--
-- Name: exposure_status_plate_idx; Type: INDEX; Schema: apogee_drp; Owner: -
--

CREATE INDEX exposure_status_plate_idx ON apogee_drp.exposure_status USING btree (plate);


--
-- Name: exposure_status_proctype_idx; Type: INDEX; Schema: apogee_drp; Owner: -
--

CREATE INDEX exposure_status_proctype_idx ON apogee_drp.exposure_status USING btree (proctype);


--
-- Name: exposure_status_telescope_idx; Type: INDEX; Schema: apogee_drp; Owner: -
--

CREATE INDEX exposure_status_telescope_idx ON apogee_drp.exposure_status USING btree (telescope);


--
-- Name: mastercal_status_caltype_idx; Type: INDEX; Schema: apogee_drp; Owner: -
--

CREATE INDEX mastercal_status_caltype_idx ON apogee_drp.mastercal_status USING btree (caltype);


--
-- Name: mastercal_status_instrument_idx; Type: INDEX; Schema: apogee_drp; Owner: -
--

CREATE INDEX mastercal_status_instrument_idx ON apogee_drp.mastercal_status USING btree (instrument);


--
-- Name: mastercal_status_name_idx; Type: INDEX; Schema: apogee_drp; Owner: -
--

CREATE INDEX mastercal_status_name_idx ON apogee_drp.mastercal_status USING btree (name);


--
-- Name: mastercal_status_telescope_idx; Type: INDEX; Schema: apogee_drp; Owner: -
--

CREATE INDEX mastercal_status_telescope_idx ON apogee_drp.mastercal_status USING btree (telescope);


--
-- Name: plan_apred_vers_idx; Type: INDEX; Schema: apogee_drp; Owner: -
--

CREATE INDEX plan_apred_vers_idx ON apogee_drp.plan USING btree (apred_vers);


--
-- Name: plan_instrument_idx; Type: INDEX; Schema: apogee_drp; Owner: -
--

CREATE INDEX plan_instrument_idx ON apogee_drp.plan USING btree (instrument);


--
-- Name: plan_mjd_idx; Type: INDEX; Schema: apogee_drp; Owner: -
--

CREATE INDEX plan_mjd_idx ON apogee_drp.plan USING btree (mjd);


--
-- Name: plan_pbskey_idx; Type: INDEX; Schema: apogee_drp; Owner: -
--

CREATE INDEX plan_pbskey_idx ON apogee_drp.plan USING btree (pbskey);


--
-- Name: plan_planfile_idx; Type: INDEX; Schema: apogee_drp; Owner: -
--

CREATE INDEX plan_planfile_idx ON apogee_drp.plan USING btree (planfile);


--
-- Name: plan_plate_idx; Type: INDEX; Schema: apogee_drp; Owner: -
--

CREATE INDEX plan_plate_idx ON apogee_drp.plan USING btree (plate);


--
-- Name: plan_platetype_idx; Type: INDEX; Schema: apogee_drp; Owner: -
--

CREATE INDEX plan_platetype_idx ON apogee_drp.plan USING btree (platetype);


--
-- Name: plan_telescope_idx; Type: INDEX; Schema: apogee_drp; Owner: -
--

CREATE INDEX plan_telescope_idx ON apogee_drp.plan USING btree (telescope);


--
-- Name: rv_status_apogee_id_idx; Type: INDEX; Schema: apogee_drp; Owner: -
--

CREATE INDEX rv_status_apogee_id_idx ON apogee_drp.rv_status USING btree (apogee_id);


--
-- Name: rv_status_apred_vers_idx; Type: INDEX; Schema: apogee_drp; Owner: -
--

CREATE INDEX rv_status_apred_vers_idx ON apogee_drp.rv_status USING btree (apred_vers);


--
-- Name: rv_status_telescope_idx; Type: INDEX; Schema: apogee_drp; Owner: -
--

CREATE INDEX rv_status_telescope_idx ON apogee_drp.rv_status USING btree (telescope);


--
-- Name: rv_visit_apogee_id_pk; Type: INDEX; Schema: apogee_drp; Owner: -
--

CREATE INDEX rv_visit_apogee_id_pk ON apogee_drp.rv_visit USING btree (apogee_id);


--
-- Name: rv_visit_fiberid_idx; Type: INDEX; Schema: apogee_drp; Owner: -
--

CREATE INDEX rv_visit_fiberid_idx ON apogee_drp.rv_visit USING btree (fiberid);


--
-- Name: rv_visit_hmag_idx; Type: INDEX; Schema: apogee_drp; Owner: -
--

CREATE INDEX rv_visit_hmag_idx ON apogee_drp.rv_visit USING btree (hmag);


--
-- Name: rv_visit_mjd_idx; Type: INDEX; Schema: apogee_drp; Owner: -
--

CREATE INDEX rv_visit_mjd_idx ON apogee_drp.rv_visit USING btree (mjd);


--
-- Name: rv_visit_plate_idx; Type: INDEX; Schema: apogee_drp; Owner: -
--

CREATE INDEX rv_visit_plate_idx ON apogee_drp.rv_visit USING btree (plate);


--
-- Name: rv_visit_telescope_idx; Type: INDEX; Schema: apogee_drp; Owner: -
--

CREATE INDEX rv_visit_telescope_idx ON apogee_drp.rv_visit USING btree (telescope);


--
-- Name: rv_visit_vheliobary_idx; Type: INDEX; Schema: apogee_drp; Owner: -
--

CREATE INDEX rv_visit_vheliobary_idx ON apogee_drp.rv_visit USING btree (vrad);


--
-- Name: rv_visit_visit_pk_idx; Type: INDEX; Schema: apogee_drp; Owner: -
--

CREATE INDEX rv_visit_visit_pk_idx ON apogee_drp.rv_visit USING btree (visit_pk);


--
-- Name: star_apogee_id_pk; Type: INDEX; Schema: apogee_drp; Owner: -
--

CREATE INDEX star_apogee_id_pk ON apogee_drp.star USING btree (apogee_id);


--
-- Name: star_catalogid_idx; Type: INDEX; Schema: apogee_drp; Owner: -
--

CREATE INDEX star_catalogid_idx ON apogee_drp.star USING btree (catalogid);


--
-- Name: star_gaiadr2_bpmag_idx; Type: INDEX; Schema: apogee_drp; Owner: -
--

CREATE INDEX star_gaiadr2_bpmag_idx ON apogee_drp.star USING btree (gaia_bpmag);


--
-- Name: star_gaiadr2_gmag_idx; Type: INDEX; Schema: apogee_drp; Owner: -
--

CREATE INDEX star_gaiadr2_gmag_idx ON apogee_drp.star USING btree (gaia_gmag);


--
-- Name: star_gaiadr2_plx_idx; Type: INDEX; Schema: apogee_drp; Owner: -
--

CREATE INDEX star_gaiadr2_plx_idx ON apogee_drp.star USING btree (gaia_plx);


--
-- Name: star_gaiadr2_pmdec_idx; Type: INDEX; Schema: apogee_drp; Owner: -
--

CREATE INDEX star_gaiadr2_pmdec_idx ON apogee_drp.star USING btree (gaia_pmdec);


--
-- Name: star_gaiadr2_pmra_idx; Type: INDEX; Schema: apogee_drp; Owner: -
--

CREATE INDEX star_gaiadr2_pmra_idx ON apogee_drp.star USING btree (gaia_pmra);


--
-- Name: star_gaiadr2_rpmag_idx; Type: INDEX; Schema: apogee_drp; Owner: -
--

CREATE INDEX star_gaiadr2_rpmag_idx ON apogee_drp.star USING btree (gaia_rpmag);


--
-- Name: star_healpix_idx; Type: INDEX; Schema: apogee_drp; Owner: -
--

CREATE INDEX star_healpix_idx ON apogee_drp.star USING btree (healpix);


--
-- Name: star_hmag_idx; Type: INDEX; Schema: apogee_drp; Owner: -
--

CREATE INDEX star_hmag_idx ON apogee_drp.star USING btree (hmag);


--
-- Name: star_hmag_idx1; Type: INDEX; Schema: apogee_drp; Owner: -
--

CREATE INDEX star_hmag_idx1 ON apogee_drp.star USING btree (hmag);


--
-- Name: star_sdss_id_idx; Type: INDEX; Schema: apogee_drp; Owner: -
--

CREATE INDEX star_sdss_id_idx ON apogee_drp.star USING btree (sdss_id);


--
-- Name: star_telescope_idx; Type: INDEX; Schema: apogee_drp; Owner: -
--

CREATE INDEX star_telescope_idx ON apogee_drp.star USING btree (telescope);


--
-- Name: star_vheliobary_idx; Type: INDEX; Schema: apogee_drp; Owner: -
--

CREATE INDEX star_vheliobary_idx ON apogee_drp.star USING btree (vrad);


--
-- Name: visit_apred_pk_idx; Type: INDEX; Schema: apogee_drp; Owner: -
--

CREATE INDEX visit_apred_pk_idx ON apogee_drp.visit USING btree (apred_vers, pk);


--
-- Name: visit_catalogid_idx; Type: INDEX; Schema: apogee_drp; Owner: -
--

CREATE INDEX visit_catalogid_idx ON apogee_drp.visit USING btree (catalogid);


--
-- Name: visit_fiberid_idx; Type: INDEX; Schema: apogee_drp; Owner: -
--

CREATE INDEX visit_fiberid_idx ON apogee_drp.visit USING btree (fiberid);


--
-- Name: visit_field_idx; Type: INDEX; Schema: apogee_drp; Owner: -
--

CREATE INDEX visit_field_idx ON apogee_drp.visit USING btree (field);


--
-- Name: visit_gaiadr2_bpmag_idx; Type: INDEX; Schema: apogee_drp; Owner: -
--

CREATE INDEX visit_gaiadr2_bpmag_idx ON apogee_drp.visit USING btree (gaia_bpmag);


--
-- Name: visit_gaiadr2_plx_idx; Type: INDEX; Schema: apogee_drp; Owner: -
--

CREATE INDEX visit_gaiadr2_plx_idx ON apogee_drp.visit USING btree (gaia_plx);


--
-- Name: visit_gaiadr2_pmdec_idx; Type: INDEX; Schema: apogee_drp; Owner: -
--

CREATE INDEX visit_gaiadr2_pmdec_idx ON apogee_drp.visit USING btree (gaia_pmdec);


--
-- Name: visit_gaiadr2_pmra_idx; Type: INDEX; Schema: apogee_drp; Owner: -
--

CREATE INDEX visit_gaiadr2_pmra_idx ON apogee_drp.visit USING btree (gaia_pmra);


--
-- Name: visit_gaiadr2_rpmag_idx; Type: INDEX; Schema: apogee_drp; Owner: -
--

CREATE INDEX visit_gaiadr2_rpmag_idx ON apogee_drp.visit USING btree (gaia_rpmag);


--
-- Name: visit_gaiadr2_sourceid_idx; Type: INDEX; Schema: apogee_drp; Owner: -
--

CREATE INDEX visit_gaiadr2_sourceid_idx ON apogee_drp.visit USING btree (gaia_sourceid);


--
-- Name: visit_hmag_idx; Type: INDEX; Schema: apogee_drp; Owner: -
--

CREATE INDEX visit_hmag_idx ON apogee_drp.visit USING btree (hmag);


--
-- Name: visit_mjd_idx; Type: INDEX; Schema: apogee_drp; Owner: -
--

CREATE INDEX visit_mjd_idx ON apogee_drp.visit USING btree (mjd);


--
-- Name: visit_plate_idx; Type: INDEX; Schema: apogee_drp; Owner: -
--

CREATE INDEX visit_plate_idx ON apogee_drp.visit USING btree (plate);


--
-- Name: visit_sdss_id_idx; Type: INDEX; Schema: apogee_drp; Owner: -
--

CREATE INDEX visit_sdss_id_idx ON apogee_drp.visit USING btree (sdss_id);


--
-- Name: visit_sdss_id_idx1; Type: INDEX; Schema: apogee_drp; Owner: -
--

CREATE INDEX visit_sdss_id_idx1 ON apogee_drp.visit USING btree (sdss_id);


--
-- Name: visit_status_instrument_idx; Type: INDEX; Schema: apogee_drp; Owner: -
--

CREATE INDEX visit_status_instrument_idx ON apogee_drp.visit_status USING btree (instrument);


--
-- Name: visit_status_mjd_idx; Type: INDEX; Schema: apogee_drp; Owner: -
--

CREATE INDEX visit_status_mjd_idx ON apogee_drp.visit_status USING btree (mjd);


--
-- Name: visit_status_plate_idx; Type: INDEX; Schema: apogee_drp; Owner: -
--

CREATE INDEX visit_status_plate_idx ON apogee_drp.visit_status USING btree (plate);


--
-- Name: visit_status_telescope_idx; Type: INDEX; Schema: apogee_drp; Owner: -
--

CREATE INDEX visit_status_telescope_idx ON apogee_drp.visit_status USING btree (telescope);


--
-- Name: visit_telescope_idx; Type: INDEX; Schema: apogee_drp; Owner: -
--

CREATE INDEX visit_telescope_idx ON apogee_drp.visit USING btree (telescope);


--
-- PostgreSQL database dump complete
--

